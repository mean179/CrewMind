"""Shared helpers for CrewMind's terminal workflows.

The shell entry points remain responsible for locating the project and loading
.env.  This module deliberately uses only the Python standard library so the
onboarding and review commands do not add an installation step.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Iterable


class CrewMindError(RuntimeError):
    """An error that should be printed as a normal command failure."""


ROOT = Path(os.environ.get("CREWMIND_ROOT", Path(__file__).resolve().parents[2])).resolve()
RUNTIME = Path(os.environ.get("CREWMIND_RUNTIME_DIR", ROOT / ".runtime")).expanduser().resolve()


def expand_path(value: str | os.PathLike[str]) -> Path:
    text = os.fspath(value)
    if text == "~":
        return Path.home()
    if text.startswith("~/"):
        return Path.home() / text[2:]
    return Path(text).expanduser()


def atomic_write(path: Path, text: str, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.tmp-{os.getpid()}")
    old_umask = os.umask(0o077)
    try:
        temp.write_text(text, encoding="utf-8")
        os.chmod(temp, mode)
        os.replace(temp, path)
    finally:
        os.umask(old_umask)
        try:
            temp.unlink()
        except FileNotFoundError:
            pass


def valid_principal(value: str) -> bool:
    return bool(re.fullmatch(r"[a-z][a-z0-9._-]{0,63}", value))


def resolve_aries() -> Path:
    configured = os.environ.get("CREWMIND_ARIES_BIN")
    if configured:
        candidate = expand_path(configured)
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return candidate
    runtime_candidate = Path(os.environ.get("CREWMIND_BIN_DIR", RUNTIME / "bin")) / "aries"
    if runtime_candidate.is_file() and os.access(runtime_candidate, os.X_OK):
        return runtime_candidate
    found = shutil.which("aries")
    if found:
        return Path(found)
    raise CrewMindError("aries client is not available; run `bin/crewmind build` or add `aries` to PATH")


def resolve_tool(name: str) -> Path | None:
    found = shutil.which(name)
    return Path(found) if found else None


def find_repo(explicit: str | None = None) -> Path:
    if explicit:
        repo = expand_path(explicit).resolve()
        if not (repo / ".aries.yaml").is_file():
            raise CrewMindError(f"{repo} has no .aries.yaml; point --repo at an enrolled repository")
        return repo
    configured = os.environ.get("CREWMIND_REPO")
    if configured:
        return find_repo(configured)
    current = Path.cwd().resolve()
    for candidate in (current, *current.parents):
        if (candidate / ".aries.yaml").is_file():
            return candidate
    raise CrewMindError("no .aries.yaml found; run inside an enrolled repository or pass --repo PATH")


def git_root(path: Path) -> Path | None:
    result = subprocess.run(
        ["git", "-C", str(path), "rev-parse", "--show-toplevel"],
        text=True,
        capture_output=True,
        check=False,
    )
    if result.returncode != 0:
        return None
    return Path(result.stdout.strip()).resolve()


def parse_aries_config(path: Path) -> dict[str, str]:
    """Read the small, stable subset of .aries.yaml CrewMind writes."""

    result: dict[str, str] = {}
    section = ""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return result
    for raw in lines:
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        indent = len(raw) - len(raw.lstrip())
        line = raw.strip()
        if indent == 0:
            key, _, value = line.partition(":")
            section = key.strip()
            if section == "project" and value.strip():
                result["project"] = _yaml_scalar(value)
            continue
        key, _, value = line.partition(":")
        key = key.strip()
        value = value.strip()
        if not value:
            continue
        if section == "server" and key == "url":
            result["server_url"] = _yaml_scalar(value)
        elif section == "forge" and key == "kind":
            result["forge_kind"] = _yaml_scalar(value)
    return result


def _yaml_scalar(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    return value


def aries_env(key: Path | None = None, extra: dict[str, str] | None = None) -> dict[str, str]:
    env = os.environ.copy()
    if key is not None:
        env["ARIES_KEY_FILE"] = str(key)
    if extra:
        env.update(extra)
    return env


def invoke_aries(
    args: Iterable[str],
    *,
    repo: Path,
    key: Path | None = None,
    json_output: bool = False,
    input_text: str | None = None,
    check: bool = True,
    extra_env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    command = [str(resolve_aries()), "-C", str(repo)]
    if json_output:
        command.append("--json")
    command.extend(args)
    result = subprocess.run(
        command,
        input=input_text,
        text=True,
        capture_output=True,
        check=False,
        env=aries_env(key, extra_env),
    )
    if check and result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        if not detail:
            detail = f"exit status {result.returncode}"
        raise CrewMindError(detail)
    return result


def aries_json(args: Iterable[str], *, repo: Path, key: Path | None = None) -> Any:
    result = invoke_aries(args, repo=repo, key=key, json_output=True)
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise CrewMindError(f"aries returned invalid JSON: {exc}") from exc


def personal_key(explicit: str | None = None) -> Path:
    candidates: list[Path] = []
    if explicit:
        candidates.append(expand_path(explicit))
    elif os.environ.get("ARIES_KEY_FILE"):
        candidates.append(expand_path(os.environ["ARIES_KEY_FILE"]))
    else:
        admin = os.environ.get("CREWMIND_ADMIN_KEY")
        if admin:
            candidates.append(expand_path(admin))
        candidates.append(Path.home() / ".ssh" / "crewmind_human-admin_ed25519")
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise CrewMindError("no human signing key selected; set ARIES_KEY_FILE or pass --key PATH")


def admin_key() -> Path:
    value = os.environ.get("CREWMIND_ADMIN_KEY")
    if not value:
        raise CrewMindError("CREWMIND_ADMIN_KEY is not configured; run from the initialized coordinator")
    path = expand_path(value)
    if not path.is_file():
        raise CrewMindError(f"coordinator admin key not found: {path}")
    return path


def print_json(value: Any) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2))
