#!/usr/bin/env python3
"""CrewMind release workbench BFF.

The browser talks to this process only.  A dedicated, read-only Aries service
principal reads coordination state; compatibility-test and component data live
in one atomically replaced JSON document on the coordinator.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from lib.crewmind_py import (
    CrewMindError,
    ROOT,
    RUNTIME,
    atomic_write,
    expand_path,
    parse_aries_config,
    resolve_aries,
    valid_principal,
)


WEB_INDEX = ROOT / "web" / "index.html"
DEFAULT_CONFIG = Path(os.environ.get("CREWMIND_WEB_CONFIG", RUNTIME / "web" / "config.json"))
READER_PRINCIPAL = "crewmind-web-reader"
MAX_BODY = 2 * 1024 * 1024
MAX_TESTS = 500
MAX_COMPONENTS = 500
SYSTEM_LABELS = {"requirement", "needs-plan", "test"}


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def today_str(offset: int = 0) -> str:
    from datetime import date, timedelta

    return (date.today() + timedelta(days=offset)).isoformat()


def bounded_text(value: Any, limit: int, default: str = "") -> str:
    text = str(value if value is not None else default).strip()
    if len(text) > limit:
        text = text[:limit]
    return text


def bounded_int(value: Any, minimum: int, maximum: int, default: int = 0) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = default
    return max(minimum, min(maximum, number))


def bounded_rate(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = 0.0
    if number != number:  # NaN
        number = 0.0
    return round(max(0.0, min(100.0, number)), 1)


def normalize_test(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    device = bounded_text(raw.get("device"), 80)
    if not device:
        return None
    blockers_raw = raw.get("blockerIssues", raw.get("blocker_issues", []))
    if isinstance(blockers_raw, str):
        blockers_raw = [part.strip() for part in re.split(r"[,，\s]+", blockers_raw) if part.strip()]
    blockers = []
    if isinstance(blockers_raw, list):
        blockers = [bounded_text(item, 64) for item in blockers_raw if bounded_text(item, 64)][:20]
    return {
        "id": bounded_text(raw.get("id"), 80) or f"test-{int(time.time() * 1000)}",
        "device": device,
        "browser": bounded_text(raw.get("browser"), 40) or "其他",
        "version": bounded_text(raw.get("version"), 40),
        "resolution": bounded_text(raw.get("resolution"), 40) or "未知分辨率",
        "passRate": bounded_rate(raw.get("passRate")),
        "defects": bounded_int(raw.get("defects"), 0, 999),
        "date": bounded_text(raw.get("date"), 10) or today_str(),
        "sample": bool(raw.get("sample")),
        "release": bounded_text(raw.get("release"), 80),
        "commit": bounded_text(raw.get("commit"), 64),
        "blockerIssues": blockers,
        "evidenceUrl": bounded_text(raw.get("evidenceUrl"), 500),
        "tester": bounded_text(raw.get("tester"), 80),
    }


def normalize_component(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    name = bounded_text(raw.get("name"), 80)
    if not name:
        return None
    deps_raw = raw.get("deps", [])
    if isinstance(deps_raw, str):
        deps_raw = re.split(r"[,，、\s]+", deps_raw)
    deps = []
    if isinstance(deps_raw, list):
        deps = [bounded_text(item, 80) for item in deps_raw if bounded_text(item, 80)][:50]
    return {
        "id": bounded_text(raw.get("id"), 80) or f"comp-{int(time.time() * 1000)}",
        "name": name,
        "version": bounded_text(raw.get("version"), 40) or "v1.0.0",
        "deps": deps,
        "usage": bounded_int(raw.get("usage"), 0, 99999),
        "changes": bounded_int(raw.get("changes"), 0, 9999),
        "lastChange": bounded_text(raw.get("lastChange"), 10) or today_str(),
        "sample": bool(raw.get("sample")),
    }


def seed_workbench() -> dict[str, Any]:
    return {
        "schema": 1,
        "revision": 1,
        "updated_at": now_iso(),
        "release": {"label": "demo-candidate", "commit": ""},
        "tests": [
            {
                "id": "s-test-1",
                "device": "Windows 11 笔记本",
                "browser": "Edge",
                "version": "144",
                "resolution": "1920×1080",
                "passRate": 98,
                "defects": 0,
                "date": today_str(-1),
                "sample": True,
                "release": "demo-candidate",
                "commit": "",
                "blockerIssues": [],
                "evidenceUrl": "",
                "tester": "demo",
            },
            {
                "id": "s-test-2",
                "device": "Windows 11 台式机",
                "browser": "Chrome",
                "version": "144",
                "resolution": "2560×1440",
                "passRate": 96,
                "defects": 0,
                "date": today_str(-1),
                "sample": True,
                "release": "demo-candidate",
                "commit": "",
                "blockerIssues": [],
                "evidenceUrl": "",
                "tester": "demo",
            },
            {
                "id": "s-test-3",
                "device": "Windows 10 办公机",
                "browser": "Firefox",
                "version": "147",
                "resolution": "1366×768",
                "passRate": 88,
                "defects": 1,
                "date": today_str(),
                "sample": True,
                "release": "demo-candidate",
                "commit": "",
                "blockerIssues": [],
                "evidenceUrl": "",
                "tester": "demo",
            },
            {
                "id": "s-test-4",
                "device": "Windows 10 办公机",
                "browser": "Edge",
                "version": "144",
                "resolution": "1366×768",
                "passRate": 91,
                "defects": 1,
                "date": today_str(),
                "sample": True,
                "release": "demo-candidate",
                "commit": "",
                "blockerIssues": [],
                "evidenceUrl": "",
                "tester": "demo",
            },
        ],
        "components": [
            {"id": "s-comp-1", "name": "CMTable", "version": "v2.4.1", "deps": ["CMVirtualList", "CMFilterBar"], "usage": 86, "changes": 12, "lastChange": today_str(-4), "sample": True},
            {"id": "s-comp-2", "name": "CMForm", "version": "v1.8.0", "deps": ["CMInput", "CMSelect"], "usage": 72, "changes": 9, "lastChange": today_str(-1), "sample": True},
            {"id": "s-comp-3", "name": "CMModal", "version": "v2.1.0", "deps": ["CMFocusTrap"], "usage": 41, "changes": 7, "lastChange": today_str(-7), "sample": True},
            {"id": "s-comp-4", "name": "CMCard", "version": "v3.0.2", "deps": ["CMIcon"], "usage": 64, "changes": 4, "lastChange": today_str(-9), "sample": True},
            {"id": "s-comp-5", "name": "CMLayout", "version": "v1.5.0", "deps": [], "usage": 58, "changes": 2, "lastChange": today_str(-21), "sample": True},
        ],
    }


class WorkbenchStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.lock = threading.RLock()
        self.data = self._load_or_seed()

    def _normalize(self, raw: Any) -> dict[str, Any]:
        if not isinstance(raw, dict):
            raise CrewMindError("workbench data is not an object")
        release = raw.get("release") if isinstance(raw.get("release"), dict) else {}
        tests = [item for item in (normalize_test(value) for value in raw.get("tests", [])) if item]
        components = [item for item in (normalize_component(value) for value in raw.get("components", [])) if item]
        if len(tests) > MAX_TESTS or len(components) > MAX_COMPONENTS:
            raise CrewMindError("workbench contains too many records")
        return {
            "schema": 1,
            "revision": bounded_int(raw.get("revision"), 1, 2**31 - 1, 1),
            "updated_at": bounded_text(raw.get("updated_at"), 64) or now_iso(),
            "release": {
                "label": bounded_text(release.get("label"), 80) or "current",
                "commit": bounded_text(release.get("commit"), 64),
            },
            "tests": tests,
            "components": components,
        }

    def _load_or_seed(self) -> dict[str, Any]:
        if self.path.exists():
            try:
                return self._normalize(json.loads(self.path.read_text(encoding="utf-8")))
            except (OSError, json.JSONDecodeError, CrewMindError) as exc:
                raise CrewMindError(f"cannot read workbench data {self.path}: {exc}") from exc
        data = seed_workbench()
        self.data = data
        self._persist(data)
        return data

    def _persist(self, data: dict[str, Any]) -> None:
        atomic_write(self.path, json.dumps(data, ensure_ascii=False, indent=2) + "\n", mode=0o600)

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            return copy.deepcopy(self.data)

    def update(self, payload: dict[str, Any]) -> dict[str, Any]:
        with self.lock:
            expected = payload.get("revision")
            if not isinstance(expected, int) or expected != self.data["revision"]:
                raise ValueError("stale revision")
            update = {
                "revision": self.data["revision"] + 1,
                "updated_at": now_iso(),
                "release": payload.get("release", self.data["release"]),
                "tests": payload.get("tests", self.data["tests"]),
                "components": payload.get("components", self.data["components"]),
            }
            normalized = self._normalize(update)
            self._persist(normalized)
            self.data = normalized
            return copy.deepcopy(normalized)


def _priority_label(priority: Any) -> str:
    try:
        number = int(priority)
    except (TypeError, ValueError):
        number = 2
    if number <= 1:
        return "P0"
    if number == 2:
        return "P1"
    return "P2"


def _stage_for(detail: dict[str, Any]) -> str:
    issue = detail.get("issue", {})
    status = issue.get("status", "open")
    if status == "closed":
        return "上线"
    gates = detail.get("gates", [])
    if issue.get("type") == "epic" and any(gate.get("kind", "human") == "human" for gate in gates):
        return "需求"
    handoff = detail.get("handoff") or {}
    if handoff.get("state") in {"done", "partial"}:
        return "提测"
    if status == "in_progress" or detail.get("claim"):
        return "开发"
    if gates:
        return "提测" if issue.get("type") != "epic" else "需求"
    return "开发"


def map_requirement(detail: dict[str, Any]) -> dict[str, Any]:
    issue = detail.get("issue", {})
    claim = detail.get("claim")
    handoff = detail.get("handoff")
    gates = detail.get("gates", [])
    items = detail.get("items", [])
    labels = issue.get("labels") or []
    due = issue.get("due")
    due_date = due[:10] if isinstance(due, str) and len(due) >= 10 else ""
    component = " / ".join(label for label in labels if label not in SYSTEM_LABELS)[:80]
    owner = issue.get("assignee") or (claim or {}).get("by") or "未认领"
    status_detail = {
        "open": "待认领",
        "blocked": "已阻塞",
        "deferred": "已延后",
        "in_progress": "处理中",
        "closed": "已关闭",
    }.get(issue.get("status", "open"), issue.get("status", "open"))
    if claim:
        status_detail = "已认领"
    elif handoff and handoff.get("state") in {"done", "partial"}:
        status_detail = "等待落地"
    elif gates and any(gate.get("kind", "human") == "human" for gate in gates):
        status_detail = "等待审批"
    item_open = sum(1 for item in items if item.get("state", "open") == "open")
    return {
        "id": issue.get("id", ""),
        "title": issue.get("title", ""),
        "owner": owner,
        "priority": _priority_label(issue.get("priority")),
        "stage": _stage_for(detail),
        "component": component,
        "dueDate": due_date,
        "sample": False,
        "server": True,
        "ariesStatus": issue.get("status", "open"),
        "ariesType": issue.get("type", "task"),
        "parent": issue.get("parent", ""),
        "body": issue.get("body", ""),
        "labels": labels,
        "statusLabel": status_detail,
        "claim": claim,
        "gates": gates,
        "acceptance_total": len(items),
        "acceptance_open": item_open,
        "dependencies": [dep.get("to") for dep in detail.get("deps", []) if dep.get("from") == issue.get("id")],
        "handoff": handoff,
        "updated_at": issue.get("updated_at"),
    }


class AriesProjection:
    def __init__(self, repo: Path, reader_key: Path, reader_principal: str) -> None:
        self.repo = repo
        self.reader_key = reader_key
        self.reader_principal = reader_principal

    def _run_json(self, args: list[str], timeout: int = 15) -> Any:
        binary = resolve_aries()
        env = os.environ.copy()
        env["ARIES_KEY_FILE"] = str(self.reader_key)
        env["ARIES_HARNESS"] = "service"
        env.pop("ARIES_SESSION", None)
        result = subprocess.run(
            [str(binary), "-C", str(self.repo), "--json", *args],
            text=True,
            capture_output=True,
            check=False,
            env=env,
            timeout=timeout,
        )
        if result.returncode != 0:
            detail = (result.stderr or result.stdout).strip()
            raise CrewMindError(detail or f"aries {' '.join(args)} failed")
        try:
            return json.loads(result.stdout)
        except json.JSONDecodeError as exc:
            raise CrewMindError(f"aries returned invalid JSON for {' '.join(args)}: {exc}") from exc

    def snapshot(self) -> dict[str, Any]:
        listing = self._run_json(["list", "--all", "-n", "200"])
        summaries = listing.get("issues", []) if isinstance(listing, dict) else []
        details: list[dict[str, Any]] = []
        load_errors: list[str] = []
        with ThreadPoolExecutor(max_workers=4) as pool:
            futures = {pool.submit(self._run_json, ["show", item["id"]]): item["id"] for item in summaries if item.get("id")}
            for future in as_completed(futures):
                issue_id = futures[future]
                try:
                    details.append(future.result())
                except Exception as exc:
                    load_errors.append(f"{issue_id}: {exc}")
        who = self._run_json(["who", "--since", "2h"])
        agents = [agent for agent in who.get("agents", []) if agent.get("principal") != self.reader_principal]
        server_actions: dict[str, dict[str, Any]] = {}
        details_by_id = {detail.get("issue", {}).get("id", ""): detail for detail in details}
        for detail in details:
            issue = detail.get("issue", {})
            for gate in detail.get("gates", []):
                if gate.get("kind", "human") != "human":
                    continue
                gate_id = gate.get("id", "")
                if not gate_id or gate_id in server_actions:
                    continue
                targets = [item for item in gate.get("holds", []) if item in details_by_id]
                target_id = targets[0] if targets else issue.get("id", "")
                target = details_by_id.get(target_id, detail).get("issue", {})
                if target.get("type") == "epic":
                    command = f"bin/crewmind review {target_id} --repo {shlex.quote(str(self.repo))}"
                else:
                    command = f"aries -C {shlex.quote(str(self.repo))} show {target_id}"
                server_actions[gate_id] = {
                    "id": "gate:" + gate_id,
                    "title": f"审批 gate：{gate.get('title', gate_id)} · {target_id}",
                    "dueDate": today_str(),
                    "priority": "P0",
                    "done": False,
                    "carriedFrom": None,
                    "sample": False,
                    "createdAt": gate.get("created_at") or now_iso(),
                    "server": True,
                    "source": "aries-gate",
                    "gateId": gate_id,
                    "issueId": target_id,
                    "command": command,
                }
            handoff = detail.get("handoff") or {}
            if handoff.get("state") == "done" and issue.get("status") != "closed":
                action_id = "land:" + issue.get("id", "")
                server_actions[action_id] = {
                    "id": action_id,
                    "title": f"审核 PR 并落地：{issue.get('title', '')} · {issue.get('id', '')}",
                    "dueDate": today_str(),
                    "priority": "P1",
                    "done": False,
                    "carriedFrom": None,
                    "sample": False,
                    "createdAt": handoff.get("at") or now_iso(),
                    "server": True,
                    "source": "aries-land",
                    "issueId": issue.get("id", ""),
                    "command": f"git switch main && git pull && aries -C {shlex.quote(str(self.repo))} land",
                }
        requirements = [map_requirement(detail) for detail in details]
        requirements.sort(key=lambda item: (item["stage"] == "上线", item["priority"], item["id"]))
        return {
            "ok": True,
            "error": "",
            "read_errors": load_errors,
            "requirements": requirements,
            "serverActions": list(server_actions.values()),
            "agents": agents,
            "now": who.get("now") or now_iso(),
        }


class SnapshotService:
    def __init__(self, config: dict[str, Any], store: WorkbenchStore, projection: AriesProjection) -> None:
        self.config = config
        self.store = store
        self.projection = projection
        self.lock = threading.RLock()
        self.condition = threading.Condition(self.lock)
        self.snapshot: dict[str, Any] | None = None
        self.version = ""
        self.last_refresh = 0.0
        self.stop_event = threading.Event()
        self.thread: threading.Thread | None = None

    def start(self) -> None:
        if self.thread and self.thread.is_alive():
            return
        self.refresh(force=True)
        self.thread = threading.Thread(target=self._run, name="crewmind-web-snapshot", daemon=True)
        self.thread.start()

    def stop(self) -> None:
        self.stop_event.set()
        with self.condition:
            self.condition.notify_all()
        if self.thread:
            self.thread.join(timeout=3)

    def _run(self) -> None:
        while not self.stop_event.wait(2.0):
            try:
                self.refresh(force=True)
            except Exception as exc:
                print(f"crewmind-web: snapshot refresh failed: {exc}", file=sys.stderr)

    def refresh(self, force: bool = False) -> dict[str, Any]:
        with self.lock:
            if not force and self.snapshot is not None and time.monotonic() - self.last_refresh < 0.75:
                return copy.deepcopy(self.snapshot)
        workbench = self.store.snapshot()
        try:
            aries = self.projection.snapshot()
        except Exception as exc:
            aries = {
                "ok": False,
                "error": str(exc),
                "requirements": [],
                "serverActions": [],
                "agents": [],
                "read_errors": [],
                "now": now_iso(),
            }
        document = {
            "generated_at": now_iso(),
            "project": {
                "id": self.config.get("project", ""),
                "name": self.config.get("project_name", "CrewMind"),
                "repo": str(self.projection.repo),
                "server_url": self.config.get("aries_url", ""),
            },
            "web": {
                "public_url": self.config.get("public_url", ""),
                "reader_principal": self.projection.reader_principal,
                "mode": "connected",
            },
            "aries": aries,
            "requirements": aries.get("requirements", []),
            "serverActions": aries.get("serverActions", []),
            "agents": aries.get("agents", []),
            "workbench": workbench,
        }
        digest_source = {
            "aries_ok": aries.get("ok"),
            "aries_error": aries.get("error"),
            "requirements": document["requirements"],
            "serverActions": document["serverActions"],
            "agents": document["agents"],
            "workbench_revision": workbench.get("revision"),
        }
        version = hashlib.sha256(
            json.dumps(digest_source, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()[:16]
        document["snapshot_version"] = version
        with self.condition:
            changed = version != self.version
            self.snapshot = document
            self.version = version
            self.last_refresh = time.monotonic()
            if changed:
                self.condition.notify_all()
            return copy.deepcopy(document)

    def get(self) -> dict[str, Any]:
        with self.lock:
            if self.snapshot is None:
                snapshot = None
                version = self.version
            else:
                snapshot = copy.deepcopy(self.snapshot)
                version = self.version
        if snapshot is None:
            return self.refresh(force=True)
        return snapshot

    def wait_for_change(self, current: str, timeout: float) -> str:
        with self.condition:
            if self.version == current:
                self.condition.wait(timeout)
            return self.version


def _json_bytes(document: Any) -> bytes:
    return json.dumps(document, ensure_ascii=False).encode("utf-8")


def make_handler(service: SnapshotService, store: WorkbenchStore, config: dict[str, Any]) -> type[BaseHTTPRequestHandler]:
    index_path = ROOT / config.get("index", "web/index.html")

    class Handler(BaseHTTPRequestHandler):
        server_version = "CrewMindWeb/1"
        sys_version = ""

        def log_message(self, fmt: str, *args: Any) -> None:
            print(f"crewmind-web: {self.address_string()} {fmt % args}", file=sys.stderr)

        def _send_bytes(self, status: int, content_type: str, body: bytes, *, cache: bool = False) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "private, max-age=60" if cache else "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            self.wfile.write(body)

        def _send_json(self, status: int, document: Any) -> None:
            self._send_bytes(status, "application/json; charset=utf-8", _json_bytes(document))

        def _send_error(self, status: int, message: str, code: str = "error") -> None:
            self._send_json(status, {"error": {"code": code, "message": message}})

        def _serve_index(self) -> None:
            try:
                body = index_path.read_bytes()
            except OSError as exc:
                self._send_error(HTTPStatus.INTERNAL_SERVER_ERROR, f"web frontend is missing: {exc}")
                return
            nonce = ""
            csp = (
                "default-src 'self'; img-src 'self' data:; "
                "style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; "
                "connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'"
            )
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Security-Policy", csp)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802
            path = urllib.parse.urlsplit(self.path).path
            if path in {"/", "/index.html"}:
                self._serve_index()
                return
            if path == "/favicon.ico":
                self.send_response(HTTPStatus.NO_CONTENT)
                self.end_headers()
                return
            if path == "/api/health":
                snapshot = service.get()
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "ok": True,
                        "aries": snapshot.get("aries", {}).get("ok", False),
                        "project": snapshot.get("project"),
                        "snapshot_version": snapshot.get("snapshot_version"),
                        "generated_at": snapshot.get("generated_at"),
                    },
                )
                return
            if path == "/api/snapshot":
                self._send_json(HTTPStatus.OK, service.get())
                return
            if path == "/api/events":
                self._serve_events()
                return
            self._send_error(HTTPStatus.NOT_FOUND, "not found", "not_found")

        def _serve_events(self) -> None:
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "keep-alive")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()
            current = service.version or service.get().get("snapshot_version", "")
            try:
                self.wfile.write(b"event: ready\ndata: {}\n\n")
                self.wfile.flush()
                while not service.stop_event.is_set():
                    changed = service.wait_for_change(current, 20.0)
                    if service.stop_event.is_set():
                        break
                    if changed and changed != current:
                        current = changed
                        payload = json.dumps({"version": changed}).encode("utf-8")
                        self.wfile.write(b"event: snapshot\ndata: " + payload + b"\n\n")
                    else:
                        self.wfile.write(b": keepalive\n\n")
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                return

        def _same_origin(self) -> bool:
            origin = self.headers.get("Origin")
            if not origin:
                return True
            host = self.headers.get("Host", "")
            return urllib.parse.urlsplit(origin).netloc == host

        def do_PUT(self) -> None:  # noqa: N802
            path = urllib.parse.urlsplit(self.path).path
            if path != "/api/workbench":
                self._send_error(HTTPStatus.NOT_FOUND, "not found", "not_found")
                return
            if not self._same_origin():
                self._send_error(HTTPStatus.FORBIDDEN, "cross-origin write refused", "forbidden")
                return
            if self.headers.get("X-CrewMind-Action") != "workbench-save":
                self._send_error(HTTPStatus.FORBIDDEN, "missing workbench action header", "forbidden")
                return
            if self.headers.get_content_type() != "application/json":
                self._send_error(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "Content-Type must be application/json")
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                length = -1
            if length <= 0 or length > MAX_BODY:
                self._send_error(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "request body is empty or too large")
                return
            try:
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                self._send_error(HTTPStatus.BAD_REQUEST, "request body is not valid JSON", "invalid")
                return
            if not isinstance(payload, dict):
                self._send_error(HTTPStatus.BAD_REQUEST, "workbench body must be an object", "invalid")
                return
            try:
                updated = store.update(payload)
            except ValueError:
                self._send_json(HTTPStatus.CONFLICT, {"error": {"code": "stale_revision", "message": "workbench changed; reload before saving"}, "workbench": store.snapshot()})
                return
            except CrewMindError as exc:
                self._send_error(HTTPStatus.BAD_REQUEST, str(exc), "invalid")
                return
            service.refresh(force=True)
            self._send_json(HTTPStatus.OK, {"ok": True, "workbench": updated})

    return Handler


def derive_web_url(aries_url: str, port: int) -> str:
    parsed = urllib.parse.urlsplit(aries_url)
    if parsed.scheme != "https" or not parsed.hostname:
        raise CrewMindError("coordinator public URL must be HTTPS before initializing the web workbench")
    default_port = "" if port == 443 else f":{port}"
    return f"https://{parsed.hostname}{default_port}"


def cmd_init(args: argparse.Namespace) -> int:
    repo = expand_path(args.repo).resolve()
    config_path = expand_path(args.config)
    config = parse_aries_config(repo / ".aries.yaml")
    project = config.get("project", "")
    aries_url = config.get("server_url", "").rstrip("/")
    if not project or not aries_url.startswith("https://"):
        raise CrewMindError(f"{repo / '.aries.yaml'} has no usable Aries project/server configuration")
    if not valid_principal(args.reader_principal):
        raise CrewMindError(f"invalid reader principal: {args.reader_principal}")
    reader_key = expand_path(args.reader_key)
    if not reader_key.is_file():
        raise CrewMindError(f"reader key not found: {reader_key}")
    if not 1 <= args.port <= 65535:
        raise CrewMindError("--port is outside 1..65535")
    if not WEB_INDEX.is_file():
        raise CrewMindError(f"web frontend is missing: {WEB_INDEX}")
    data_path = expand_path(args.data)
    WorkbenchStore(data_path)
    public_url = args.public_url.rstrip("/") if args.public_url else derive_web_url(aries_url, args.port)
    document = {
        "version": 1,
        "repo": str(repo),
        "project": project,
        "project_name": os.environ.get("CREWMIND_PROJECT_NAME", "CrewMind"),
        "aries_url": aries_url,
        "reader_principal": args.reader_principal,
        "reader_key": str(reader_key),
        "host": args.host,
        "port": args.port,
        "public_url": public_url,
        "data": str(data_path),
        "index": str(WEB_INDEX.relative_to(ROOT)),
    }
    atomic_write(config_path, json.dumps(document, ensure_ascii=False, indent=2) + "\n", mode=0o600)
    print(f"Web workbench config: {config_path}")
    print(f"Frontend URL: {public_url}")
    print(f"Aries reader: {args.reader_principal} ({reader_key})")
    return 0


def load_config(path: Path) -> dict[str, Any]:
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise CrewMindError(f"cannot read web config {path}: {exc}") from exc
    required = ("repo", "reader_key", "reader_principal", "host", "port", "data")
    if not isinstance(config, dict) or any(not config.get(field) for field in required):
        raise CrewMindError(f"web config {path} is incomplete")
    return config


def cmd_serve(args: argparse.Namespace) -> int:
    config = load_config(expand_path(args.config))
    repo = Path(config["repo"])
    if not (repo / ".aries.yaml").is_file():
        raise CrewMindError(f"configured repository has no .aries.yaml: {repo}")
    store = WorkbenchStore(Path(config["data"]))
    projection = AriesProjection(repo, Path(config["reader_key"]), config["reader_principal"])
    service = SnapshotService(config, store, projection)
    service.start()
    handler = make_handler(service, store, config)
    server = ThreadingHTTPServer((config["host"], int(config["port"])), handler)
    server.daemon_threads = True
    print(f"CrewMind web workbench listening on http://{config['host']}:{config['port']}/", flush=True)
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        service.stop()
        server.server_close()
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="crewmind web")
    sub = parser.add_subparsers(dest="command", required=True)
    init = sub.add_parser("init-config")
    init.add_argument("--repo", required=True)
    init.add_argument("--reader-principal", default=READER_PRINCIPAL)
    init.add_argument("--reader-key", required=True)
    init.add_argument("--host", default=os.environ.get("CREWMIND_WEB_HOST", "127.0.0.1"))
    init.add_argument("--port", type=int, default=int(os.environ.get("CREWMIND_WEB_PORT", "9443")))
    init.add_argument("--public-url", default="")
    init.add_argument("--config", default=str(DEFAULT_CONFIG))
    init.add_argument("--data", default=os.environ.get("CREWMIND_WEB_DATA", str(RUNTIME / "web" / "workbench.json")))
    init.set_defaults(func=cmd_init)
    serve = sub.add_parser("serve")
    serve.add_argument("--config", default=str(DEFAULT_CONFIG))
    serve.set_defaults(func=cmd_serve)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.func(args))
    except CrewMindError as exc:
        print(f"crewmind-web: error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
