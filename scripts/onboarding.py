#!/usr/bin/env python3
"""One-time onboarding exchange and Harness connectivity setup."""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable

from lib.crewmind_py import (
    CrewMindError,
    RUNTIME,
    admin_key,
    aries_env,
    atomic_write,
    expand_path,
    git_root,
    invoke_aries,
    parse_aries_config,
    resolve_aries,
    resolve_tool,
    valid_principal,
)


HARNESSES = ("claude-code", "codex", "dsh")
TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{32,128}$")
PUBLIC_KEY_RE = re.compile(r"^ssh-ed25519 ([A-Za-z0-9+/]+={0,2})(?:[ \t]+([^\r\n]*))?$")
FINGERPRINT_RE = re.compile(r"^SHA256:[A-Za-z0-9+/]+=*$")
UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


def parse_duration(value: str) -> timedelta:
    match = re.fullmatch(r"(\d+)([mh])", value.strip())
    if not match:
        raise CrewMindError("--expires must look like 10m or 1h")
    amount = int(match.group(1))
    unit = match.group(2)
    if amount <= 0:
        raise CrewMindError("--expires must be positive")
    duration = timedelta(minutes=amount) if unit == "m" else timedelta(hours=amount)
    if duration > timedelta(hours=24):
        raise CrewMindError("--expires cannot exceed 24h")
    return duration


def one_line_public_key(text: str) -> tuple[str, str]:
    key = text.strip()
    if "\n" in key or "\r" in key:
        raise CrewMindError("the member sent more than one public key")
    match = PUBLIC_KEY_RE.fullmatch(key)
    if not match:
        raise CrewMindError("only an unadorned ssh-ed25519 public key can be enrolled")
    try:
        blob = base64.b64decode(match.group(1), validate=True)
    except ValueError as exc:
        raise CrewMindError("the public key is not valid base64") from exc
    if len(blob) < 51:
        raise CrewMindError("the public key is too short to be an Ed25519 key")
    ssh_keygen = resolve_tool("ssh-keygen")
    if not ssh_keygen:
        raise CrewMindError("ssh-keygen is required to enroll a public key")
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", delete=False) as handle:
        handle.write(key + "\n")
        temporary = Path(handle.name)
    try:
        os.chmod(temporary, 0o600)
        result = subprocess.run(
            [str(ssh_keygen), "-lf", str(temporary), "-E", "sha256"],
            text=True,
            capture_output=True,
            check=False,
        )
    finally:
        temporary.unlink(missing_ok=True)
    if result.returncode != 0:
        raise CrewMindError((result.stderr or "ssh-keygen rejected the public key").strip())
    fields = result.stdout.split()
    fingerprint = fields[1] if len(fields) > 1 else ""
    if not FINGERPRINT_RE.fullmatch(fingerprint):
        raise CrewMindError("ssh-keygen returned no usable fingerprint")
    return key, fingerprint


def _json_error(message: str, code: str = "invalid") -> bytes:
    return json.dumps({"error": {"code": code, "message": message}}, ensure_ascii=False).encode()


@dataclass(frozen=True)
class Invitation:
    token: str
    public: dict[str, Any]


class InviteSession:
    def __init__(
        self,
        invitation: Invitation,
        enroll: Callable[[str, str], dict[str, Any]],
        expires_at: datetime,
    ) -> None:
        self.invitation = invitation
        self._enroll = enroll
        self.expires_at = expires_at
        self.lock = threading.Lock()
        self.result: dict[str, Any] | None = None
        self.fingerprint = ""
        self.event = threading.Event()

    def describe(self) -> dict[str, Any]:
        if datetime.now(timezone.utc) >= self.expires_at:
            raise CrewMindError("invitation expired")
        return dict(self.invitation.public)

    def redeem(self, public_key: str) -> tuple[dict[str, Any], bool]:
        if datetime.now(timezone.utc) >= self.expires_at:
            raise CrewMindError("invitation expired")
        key, fingerprint = one_line_public_key(public_key)
        with self.lock:
            if self.result is not None:
                if fingerprint == self.fingerprint:
                    return dict(self.result), False
                raise CrewMindError("invitation was already redeemed by another key")
            result = self._enroll(key, fingerprint)
            self.result = dict(result)
            self.fingerprint = fingerprint
            return dict(result), True


def make_invite_handler(session: InviteSession) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        server_version = "CrewMindInvite/1"
        sys_version = ""

        def log_message(self, _format: str, *_args: Any) -> None:
            return

        def _path_token(self) -> str | None:
            parsed = urllib.parse.urlsplit(self.path)
            prefix = "/invite/"
            if parsed.query or parsed.fragment or not parsed.path.startswith(prefix):
                return None
            token = parsed.path[len(prefix) :]
            return token if TOKEN_RE.fullmatch(token) else None

        def _reply(self, status: int, document: dict[str, Any]) -> None:
            body = json.dumps(document, ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
            self.wfile.flush()

        def _reply_error(self, status: int, message: str, code: str = "invalid") -> None:
            body = _json_error(message, code)
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
            self.wfile.flush()

        def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
            token = self._path_token()
            if token != session.invitation.token:
                self._reply_error(404, "invitation not found", "not_found")
                return
            try:
                self._reply(200, session.describe())
            except CrewMindError as exc:
                self._reply_error(410, str(exc), "expired")

        def do_POST(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
            token = self._path_token()
            if token != session.invitation.token:
                self._reply_error(404, "invitation not found", "not_found")
                return
            if self.headers.get_content_type() != "application/json":
                self._reply_error(415, "Content-Type must be application/json", "unsupported_media_type")
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                length = -1
            if length <= 0 or length > 64 * 1024:
                self._reply_error(400, "request body is empty or too large", "invalid")
                return
            try:
                document = json.loads(self.rfile.read(length).decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                self._reply_error(400, "request body is not valid JSON", "invalid")
                return
            public_key = document.get("public_key") if isinstance(document, dict) else None
            if not isinstance(public_key, str):
                self._reply_error(400, "public_key is required", "invalid")
                return
            try:
                result, fresh = session.redeem(public_key)
            except CrewMindError as exc:
                message = str(exc)
                if "already redeemed" in message:
                    self._reply_error(409, message, "already_redeemed")
                elif "expired" in message:
                    self._reply_error(410, message, "expired")
                else:
                    self._reply_error(400, message, "invalid")
                return
            except Exception as exc:  # keep the invitation process alive for a retry
                print(f"crewmind: enrollment failed unexpectedly: {exc}", file=sys.stderr)
                self._reply_error(500, "the coordinator could not complete enrollment", "internal")
                return
            try:
                self._reply(200, {"ok": True, "created": fresh, **result})
            except OSError:
                # The account was created even if the response could not be
                # delivered. Stop waiting so the operator sees completion.
                pass
            finally:
                session.event.set()

    return Handler


class AdminEnroller:
    def __init__(self, principal: str, owner: str, admin_repo: Path, aries: Path) -> None:
        self.principal = principal
        self.owner = owner
        self.admin_repo = admin_repo
        self.aries = aries
        self.key = admin_key()
        self.principal_created = False

    def preflight(self) -> None:
        show = subprocess.run(
            [str(self.aries), "-C", str(self.admin_repo), "admin", "principal", "show", self.principal],
            text=True,
            capture_output=True,
            check=False,
            env=aries_env(self.key),
        )
        if show.returncode == 0:
            raise CrewMindError(
                f"principal {self.principal} already exists; use a new Agent-instance name in the invitation"
            )

    def enroll(self, public_key: str, fingerprint: str) -> dict[str, Any]:
        if not self.principal_created:
            existing = subprocess.run(
                [str(self.aries), "-C", str(self.admin_repo), "admin", "principal", "show", self.principal],
                text=True,
                capture_output=True,
                check=False,
                env=aries_env(self.key),
            )
            if existing.returncode == 0:
                raise CrewMindError(
                    f"principal {self.principal} appeared while the invitation was open; use another instance name"
                )
            invoke_aries(
                ["admin", "principal", "add", self.principal, "--kind", "agent", "--owner", self.owner],
                repo=self.admin_repo,
                key=self.key,
            )
            self.principal_created = True

        with tempfile.NamedTemporaryFile("w", encoding="utf-8", delete=False) as handle:
            handle.write(public_key + "\n")
            public_file = Path(handle.name)
        try:
            os.chmod(public_file, 0o600)
            result = invoke_aries(
                [
                    "admin",
                    "key",
                    "add",
                    self.principal,
                    str(public_file),
                    "--expires",
                    os.environ.get("CREWMIND_AGENT_KEY_EXPIRY", "30d"),
                ],
                repo=self.admin_repo,
                key=self.key,
                check=False,
            )
            if result.returncode != 0:
                keys = invoke_aries(
                    ["admin", "key", "list", self.principal],
                    repo=self.admin_repo,
                    key=self.key,
                    check=False,
                )
                if keys.returncode != 0 or fingerprint not in keys.stdout:
                    detail = (result.stderr or result.stdout).strip()
                    raise CrewMindError(detail or "the coordinator refused the Agent key")
        finally:
            public_file.unlink(missing_ok=True)

        return {
            "principal": self.principal,
            "kind": "agent",
            "owner": self.owner,
            "fingerprint": fingerprint,
        }


def invitation_document(
    *,
    server_url: str,
    project: str,
    project_name: str,
    principal: str,
    owner: str,
    harness: str,
    expires_at: datetime,
) -> dict[str, Any]:
    return {
        "version": 1,
        "server_url": server_url.rstrip("/"),
        "project": project,
        "project_name": project_name,
        "principal": principal,
        "kind": "agent",
        "owner": owner,
        "harness": harness,
        "expires_at": expires_at.isoformat().replace("+00:00", "Z"),
    }


def _coordinator_project() -> tuple[str, str, str, Path]:
    admin_repo = Path(os.environ.get("CREWMIND_ADMIN_REPO_DIR", RUNTIME / "admin-repo"))
    config = parse_aries_config(admin_repo / ".aries.yaml")
    project = config.get("project", "")
    server_url = config.get("server_url", "")
    if not UUID_RE.fullmatch(project):
        raise CrewMindError("coordinator admin repository has no valid project UUID")
    if not server_url.startswith("https://"):
        raise CrewMindError("coordinator public URL must use HTTPS")
    return project, server_url.rstrip("/"), os.environ.get("CREWMIND_PROJECT_NAME", "crewmind"), admin_repo


def _serve_has_port(port: int) -> bool:
    result = subprocess.run(
        ["tailscale", "serve", "status", "--json"],
        text=True,
        capture_output=True,
        check=False,
    )
    if result.returncode != 0:
        return False
    try:
        data = json.loads(result.stdout or "{}")
    except json.JSONDecodeError:
        return False
    if str(port) in data.get("TCP", {}):
        return True
    return any(name.endswith(f":{port}") for name in data.get("Web", {}))


class TemporaryServe:
    def __init__(self, port: int) -> None:
        self.port = port
        self.process: subprocess.Popen[str] | None = None
        self.log_file = Path(os.environ.get("CREWMIND_LOG_DIR", RUNTIME / "logs")) / f"invite-serve-{port}.log"

    def start(self) -> None:
        tailscale = resolve_tool("tailscale")
        if not tailscale:
            raise CrewMindError("tailscale is required for invite; use --no-tailscale only for local tests")
        if _serve_has_port(self.port):
            raise CrewMindError(f"Tailscale Serve port {self.port} is already in use; choose another --port")
        self.log_file.parent.mkdir(parents=True, exist_ok=True)
        log = self.log_file.open("w", encoding="utf-8")
        self.process = subprocess.Popen(
            [str(tailscale), "serve", "--yes", f"--https={self.port}", f"http://127.0.0.1:{self.port}"],
            text=True,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        log.close()
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                detail = self.log_file.read_text(encoding="utf-8", errors="replace").strip()
                raise CrewMindError(f"tailscale serve exited early: {detail or self.process.returncode}")
            # A foreground `tailscale serve` prints the URL when its local
            # proxy is ready, but does not add the handler to the persisted
            # `serve status` document.  Process output is therefore the
            # readiness signal for this temporary mapping.
            detail = self.log_file.read_text(encoding="utf-8", errors="replace")
            if "Available within your tailnet" in detail and f":{self.port}/" in detail:
                return
            time.sleep(0.2)
        self.stop()
        raise CrewMindError(f"Tailscale Serve did not expose port {self.port}; see {self.log_file}")

    def stop(self) -> None:
        if self.process is None or self.process.poll() is not None:
            return
        self.process.terminate()
        try:
            self.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait(timeout=5)


def cmd_invite(args: argparse.Namespace) -> int:
    if not valid_principal(args.principal):
        raise CrewMindError(f"invalid principal name: {args.principal}")
    if not valid_principal(args.owner):
        raise CrewMindError(f"invalid owner principal name: {args.owner}")
    if args.harness not in HARNESSES:
        raise CrewMindError("--harness must be claude-code, codex, or dsh")
    if not 1 <= args.port <= 65535:
        raise CrewMindError("--port must be between 1 and 65535")

    expires_at = datetime.now(timezone.utc) + parse_duration(args.expires)
    project, aries_url, project_name, admin_repo = _coordinator_project()
    aries = resolve_aries()
    enroller = AdminEnroller(args.principal, args.owner, admin_repo, aries)
    enroller.preflight()
    token = secrets.token_urlsafe(32)
    public = invitation_document(
        server_url=aries_url,
        project=project,
        project_name=project_name,
        principal=args.principal,
        owner=args.owner,
        harness=args.harness,
        expires_at=expires_at,
    )
    session = InviteSession(Invitation(token=token, public=public), enroller.enroll, expires_at)
    handler = make_invite_handler(session)

    try:
        server = ThreadingHTTPServer(("127.0.0.1", args.port), handler)
    except OSError as exc:
        raise CrewMindError(f"cannot listen on 127.0.0.1:{args.port}: {exc}") from exc
    server.daemon_threads = True

    serve: TemporaryServe | None = None
    if args.no_tailscale:
        invite_base = args.public_url.rstrip("/") if args.public_url else f"http://127.0.0.1:{args.port}"
    else:
        serve = TemporaryServe(args.port)
        parsed = urllib.parse.urlsplit(aries_url)
        host = parsed.hostname
        if not host:
            server.server_close()
            raise CrewMindError(f"cannot derive an invitation host from {aries_url}")
        invite_host = urllib.parse.urlsplit(args.public_url).hostname if args.public_url else host
        if not invite_host:
            server.server_close()
            raise CrewMindError("--public-url has no host")
        invite_base = f"https://{invite_host}:{args.port}"

    invite_url = f"{invite_base}/invite/{token}"
    thread = threading.Thread(target=server.serve_forever, name="crewmind-invite", daemon=True)
    try:
        thread.start()
        if serve:
            serve.start()
        print(f"CrewMind invitation ready\n\n  {invite_url}\n")
        print(f"  principal: {args.principal}")
        print(f"  harness:   {args.harness}")
        print(f"  owner:     {args.owner}")
        print(f"  expires:   {expires_at.isoformat().replace('+00:00', 'Z')}\n")
        print("On the member machine run:")
        print(f"  bin/crewmind join '{invite_url}' --repo /path/to/repo")
        print("\nWaiting for the member machine; press Ctrl-C to cancel...", flush=True)
        while not session.event.wait(0.25):
            if datetime.now(timezone.utc) >= expires_at:
                raise CrewMindError("invitation expired before it was used")
        # Let the successful response reach the client before shutting Serve down.
        time.sleep(0.5)
        if session.result:
            print(
                "Enrolled "
                f"{session.result['principal']} ({session.result['fingerprint']}); invitation consumed."
            )
        return 0
    finally:
        server.shutdown()
        server.server_close()
        if serve:
            serve.stop()


def _http_json(url: str, *, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    data = None
    headers = {"Accept": "application/json"}
    if payload is not None:
        data = json.dumps(payload).encode()
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, headers=headers)
    try:
        with opener.open(request, timeout=60) as response:
            document = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            detail = json.loads(exc.read().decode("utf-8")).get("error", {}).get("message", "")
        except (json.JSONDecodeError, UnicodeDecodeError):
            detail = ""
        finally:
            exc.close()
        raise CrewMindError(detail or f"invitation endpoint returned HTTP {exc.code}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise CrewMindError(f"cannot reach the coordinator invitation endpoint: {exc}") from exc
    if not isinstance(document, dict):
        raise CrewMindError("invitation endpoint returned an invalid response")
    return document


def _validate_invitation(url: str, document: dict[str, Any]) -> dict[str, Any]:
    if document.get("version") != 1:
        raise CrewMindError("unsupported invitation version")
    for field in ("server_url", "project", "principal", "owner", "harness"):
        if not isinstance(document.get(field), str) or not document[field]:
            raise CrewMindError(f"invitation is missing {field}")
    if not valid_principal(document["principal"]):
        raise CrewMindError("invitation contains an invalid principal")
    if not valid_principal(document["owner"]):
        raise CrewMindError("invitation contains an invalid owner")
    if document["harness"] not in HARNESSES:
        raise CrewMindError("invitation contains an unsupported harness")
    if not UUID_RE.fullmatch(document["project"]):
        raise CrewMindError("invitation contains an invalid project UUID")
    parsed = urllib.parse.urlsplit(document["server_url"])
    local_test = parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "localhost"}
    if parsed.scheme != "https" and not local_test:
        raise CrewMindError("invitation coordinator URL must use HTTPS")
    invite_host = urllib.parse.urlsplit(url).hostname
    if not invite_host or invite_host != parsed.hostname:
        raise CrewMindError("invitation URL and coordinator URL name different hosts")
    if not isinstance(document.get("expires_at"), str):
        raise CrewMindError("invitation has no expiry")
    try:
        expires_at = datetime.fromisoformat(document["expires_at"].replace("Z", "+00:00"))
    except ValueError as exc:
        raise CrewMindError("invitation expiry is malformed") from exc
    if expires_at <= datetime.now(timezone.utc):
        raise CrewMindError("invitation is already expired")
    return document


def _detect_forge(repo: Path) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo), "config", "--get", "remote.origin.url"],
        text=True,
        capture_output=True,
        check=False,
    )
    return "github" if "github.com" in result.stdout.lower() else "none"


def write_aries_config(repo: Path, project: str, server_url: str) -> bool:
    config_path = repo / ".aries.yaml"
    if config_path.exists():
        current = parse_aries_config(config_path)
        if current.get("project") != project or current.get("server_url", "").rstrip("/") != server_url.rstrip("/"):
            raise CrewMindError(f"{config_path} points at a different Aries project or coordinator")
        return False
    text = (
        f"project: {project}\n"
        "server:\n"
        f"  url: {server_url.rstrip('/')}\n"
        "forge:\n"
        f"  kind: {_detect_forge(repo)}\n"
    )
    atomic_write(config_path, text, mode=0o644)
    return True


def _preflight_harness(harness: str) -> None:
    if harness == "claude-code":
        if resolve_tool("claude") is None:
            raise CrewMindError("claude is not installed or not on PATH")
    elif harness == "codex":
        if resolve_tool("codex") is None:
            raise CrewMindError("codex is not installed or not on PATH")
    elif harness == "dsh":
        if resolve_tool("dsh") is None:
            raise CrewMindError("dsh is not installed or not on PATH")
        profiles = dsh_profile_files()
        if not profiles:
            raise CrewMindError("no DSH profile patch files found under ~/.dsh/profiles; start DSH once first")
        conflicts = [path for path in profiles if _has_unmanaged_aries(path)]
        if conflicts:
            joined = ", ".join(str(path) for path in conflicts)
            raise CrewMindError(
                f"DSH already defines mcp-aries outside CrewMind markers in {joined}; "
                "remove or rename that entry so join can update it safely"
            )


def dsh_profile_files(root: Path | None = None) -> list[Path]:
    profiles = root or Path.home() / ".dsh" / "profiles"
    if not profiles.is_dir():
        return []
    return sorted(path for path in profiles.glob("*/cordis.patch.yml") if path.is_file())


def _yaml_quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def dsh_patch_text(repo: Path, key: Path, aries: Path, *, markers: bool = True) -> str:
    lines = [
        "- insert:",
        "    - id: mcp-aries",
        "      name: '@deepseek-ai/dsh-mcp-client'",
        "      config:",
        "        transport: stdio",
        "        serverName: aries",
        f"        command: {_yaml_quote(str(aries))}",
        f"        args: ['-C', {_yaml_quote(str(repo))}, 'mcp']",
        f"        cwd: {_yaml_quote(str(repo))}",
        "        env:",
        "          ARIES_HARNESS: dsh",
        f"          ARIES_KEY_FILE: {_yaml_quote(str(key))}",
    ]
    body = "\n".join(lines) + "\n"
    if not markers:
        return body
    return "# BEGIN crewmind:aries\n" + body + "# END crewmind:aries\n"


def merge_dsh_profile(path: Path, block: str) -> str:
    original = path.read_text(encoding="utf-8")
    begin = "# BEGIN crewmind:aries"
    end = "# END crewmind:aries"
    if begin in original and end in original:
        prefix = original.split(begin, 1)[0]
        suffix = original.split(end, 1)[1]
        return prefix + block + suffix.lstrip("\n")
    if re.search(r"(?m)^\s*-?\s*id:\s*['\"]?mcp-aries['\"]?\s*$", original):
        raise CrewMindError(
            f"{path} already defines mcp-aries outside CrewMind markers; remove or rename it before automatic setup"
        )
    separator = "" if not original or original.endswith("\n") else "\n"
    addition = ("\n" if original.strip() else "") + block
    return original + separator + addition


def configure_dsh(repo: Path, key: Path, aries: Path, profile_root: Path | None = None) -> tuple[list[Path], list[Path]]:
    profiles = dsh_profile_files(profile_root)
    if not profiles:
        raise CrewMindError("no DSH profile patch files found; open a DSH profile once and retry")
    conflicts = [path for path in profiles if _has_unmanaged_aries(path)]
    if conflicts:
        raise CrewMindError(
            "DSH already defines mcp-aries outside CrewMind markers in "
            + ", ".join(str(path) for path in conflicts)
        )
    block = dsh_patch_text(repo, key, aries)
    changed: list[Path] = []
    skipped: list[Path] = []
    for profile in profiles:
        before = profile.read_text(encoding="utf-8")
        after = merge_dsh_profile(profile, block)
        if after == before:
            skipped.append(profile)
            continue
        atomic_write(profile, after, mode=profile.stat().st_mode & 0o777)
        changed.append(profile)
    return changed, skipped


def _has_unmanaged_aries(path: Path) -> bool:
    text = path.read_text(encoding="utf-8")
    if "# BEGIN crewmind:aries" in text:
        return False
    return bool(re.search(r"(?m)^\s*-?\s*id:\s*['\"]?mcp-aries['\"]?\s*$", text))


def _ensure_key(principal: str, key: Path) -> str:
    ssh_keygen = resolve_tool("ssh-keygen")
    if not ssh_keygen:
        raise CrewMindError("ssh-keygen is required to create the Agent identity")
    key.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(key.parent, 0o700)
    if not key.exists():
        result = subprocess.run(
            [str(ssh_keygen), "-q", "-t", "ed25519", "-N", "", "-f", str(key), "-C", f"{principal}@crewmind"],
            text=True,
            capture_output=True,
            check=False,
        )
        if result.returncode != 0:
            raise CrewMindError((result.stderr or "ssh-keygen could not create the identity").strip())
    os.chmod(key, 0o600)
    public_path = Path(str(key) + ".pub")
    if not public_path.exists():
        result = subprocess.run(
            [str(ssh_keygen), "-y", "-f", str(key)],
            text=True,
            capture_output=True,
            check=False,
        )
        if result.returncode != 0:
            raise CrewMindError((result.stderr or "cannot derive the public key").strip())
        atomic_write(public_path, result.stdout.strip() + "\n", mode=0o644)
    return public_path.read_text(encoding="utf-8").strip()


def cmd_join(args: argparse.Namespace) -> int:
    parsed = urllib.parse.urlsplit(args.url)
    if parsed.scheme not in {"https", "http"} or not parsed.hostname:
        raise CrewMindError("join expects the complete invitation URL")
    if parsed.query or parsed.fragment or not parsed.path.startswith("/invite/"):
        raise CrewMindError("join expects the complete invitation URL")
    invitation = _validate_invitation(args.url, _http_json(args.url))
    principal = invitation["principal"]
    harness = invitation["harness"]
    server_url = invitation["server_url"].rstrip("/")
    project = invitation["project"]

    repo_input = expand_path(args.repo) if args.repo else Path.cwd()
    if not repo_input.is_dir():
        raise CrewMindError(f"repository directory does not exist: {repo_input}")
    repo = git_root(repo_input)
    if repo is None:
        raise CrewMindError(f"{repo_input} is not a git checkout")
    config_path = repo / ".aries.yaml"
    if config_path.exists():
        current = parse_aries_config(config_path)
        if current.get("project") != project or current.get("server_url", "").rstrip("/") != server_url:
            raise CrewMindError(f"{config_path} belongs to another Aries project or coordinator")

    aries = resolve_aries()
    _preflight_harness(harness)
    key = expand_path(args.key) if args.key else Path.home() / ".ssh" / f"crewmind_{principal}_ed25519"
    public_key = _ensure_key(principal, key)
    _, fingerprint = one_line_public_key(public_key)
    result = _http_json(args.url, payload={"public_key": public_key})
    if not result.get("ok") or result.get("principal") != principal or result.get("fingerprint") != fingerprint:
        raise CrewMindError("coordinator returned an unexpected enrollment result")

    wrote_config = write_aries_config(repo, project, server_url)
    try:
        if harness in {"claude-code", "codex"}:
            env = aries_env(key, {"ARIES_HARNESS": harness})
            command = [str(aries), "-C", str(repo), "setup", harness, "--write", "--command", str(aries)]
            setup = subprocess.run(command, text=True, capture_output=True, check=False, env=env)
            if setup.returncode != 0:
                raise CrewMindError((setup.stderr or setup.stdout or f"aries setup {harness} failed").strip())
            check = subprocess.run(
                [str(aries), "-C", str(repo), "setup", harness, "--check"],
                text=True,
                capture_output=True,
                check=False,
                env=env,
            )
            if check.returncode != 0:
                raise CrewMindError((check.stderr or check.stdout or f"aries setup {harness} check failed").strip())
        else:
            changed, skipped = configure_dsh(repo, key, aries)
    except CrewMindError as exc:
        raise CrewMindError(
            f"identity {principal} is registered, but {harness} configuration failed: {exc}; "
            f"fix this and run `bin/crewmind setup-agent --harness {harness} --repo {repo} --key {key}`"
        ) from exc

    whoami = invoke_aries(["whoami"], repo=repo, key=key, check=False)
    if whoami.returncode != 0:
        raise CrewMindError((whoami.stderr or whoami.stdout or "the new identity could not sign in").strip())
    ready = invoke_aries(["ready", "-n", "1"], repo=repo, key=key, check=False)

    print(f"Joined {invitation.get('project_name', project)} as {principal} ({harness}).")
    print(f"  private key: {key}")
    print(f"  repository:  {repo}")
    if wrote_config:
        print(f"  wrote:       {config_path}")
    else:
        print(f"  kept:        {config_path}")
    if harness == "dsh":
        for path in changed:
            print(f"  configured:  {path}")
        for path in skipped:
            print(f"  kept existing mcp-aries entry: {path}")
        print("Restart DSH, then have the new session call the `mcp__aries__prime` tool first.")
    else:
        print(f"Restart {harness} so it reloads the Aries MCP configuration.")
    if ready.returncode != 0:
        print(f"warning: connected, but `aries ready` failed: {(ready.stderr or ready.stdout).strip()}", file=sys.stderr)
    print(f"session environment: ARIES_KEY_FILE={key}")
    return 0


def cmd_configure_dsh(args: argparse.Namespace) -> int:
    repo = Path(args.repo).resolve()
    key = expand_path(args.key)
    aries = resolve_aries()
    if not (repo / ".aries.yaml").is_file():
        raise CrewMindError(f"{repo} has no .aries.yaml")
    if not key.is_file():
        raise CrewMindError(f"private key not found: {key}")
    profile_root = expand_path(args.profile_root) if args.profile_root else None
    changed, skipped = configure_dsh(repo, key, aries, profile_root)
    for path in changed:
        print(f"configured {path}")
    for path in skipped:
        print(f"kept existing mcp-aries entry in {path}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="crewmind onboarding")
    sub = parser.add_subparsers(dest="command", required=True)

    invite = sub.add_parser("invite", help="open a one-time enrollment invitation and wait for its member")
    invite.add_argument("--harness", required=True, choices=HARNESSES)
    invite.add_argument("--principal", required=True, help="new Agent-instance principal name")
    invite.add_argument("--owner", default=os.environ.get("CREWMIND_ADMIN_PRINCIPAL", "human-admin"))
    invite.add_argument("--expires", default="10m")
    invite.add_argument("--port", type=int, default=int(os.environ.get("CREWMIND_INVITE_PORT", "8543")))
    invite.add_argument("--public-url", default="", help="override the invitation URL origin")
    invite.add_argument("--no-tailscale", action="store_true", help="use a local HTTP URL without changing Tailscale Serve")
    invite.set_defaults(func=cmd_invite)

    join = sub.add_parser("join", help="redeem an invitation and configure this member machine")
    join.add_argument("url")
    join.add_argument("--repo", help="local clone of the project repository (defaults to the current git checkout)")
    join.add_argument("--key", help="private key to create or reuse (defaults under ~/.ssh)")
    join.set_defaults(func=cmd_join)

    configure = sub.add_parser("configure-dsh", help="merge Aries into every existing DSH profile")
    configure.add_argument("--repo", required=True)
    configure.add_argument("--key", required=True)
    configure.add_argument("--profile-root")
    configure.set_defaults(func=cmd_configure_dsh)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.func(args))
    except CrewMindError as exc:
        print(f"crewmind: error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\ncrewmind: cancelled", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
