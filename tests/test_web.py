from __future__ import annotations

import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import web_server  # noqa: E402


class FakeProjection:
    def __init__(self, repo: Path) -> None:
        self.repo = repo
        self.reader_principal = "crewmind-web-reader"

    def snapshot(self):
        return {
            "ok": True,
            "error": "",
            "read_errors": [],
            "requirements": [
                {
                    "id": "cm-req00001",
                    "title": "Requirement",
                    "owner": "agent-demo",
                    "priority": "P0",
                    "stage": "需求",
                    "component": "demo",
                    "dueDate": "",
                    "server": True,
                    "ariesStatus": "open",
                    "ariesType": "epic",
                    "statusLabel": "等待审批",
                    "claim": None,
                    "gates": [{"id": "cm-gate0001", "title": "Approve plan"}],
                    "acceptance_total": 0,
                    "acceptance_open": 0,
                    "dependencies": [],
                    "handoff": None,
                    "updated_at": "2026-12-19T00:00:00Z",
                }
            ],
            "serverActions": [
                {
                    "id": "gate:cm-gate0001",
                    "title": "Review plan",
                    "dueDate": "2026-12-19",
                    "priority": "P0",
                    "command": "bin/crewmind review cm-req00001",
                }
            ],
            "agents": [
                {
                    "principal": "agent-demo",
                    "harness": "dsh",
                    "session": "session-demo",
                    "last_seen": "2026-12-19T00:00:00Z",
                    "claims": ["cm-req00001"],
                }
            ],
            "now": "2026-12-19T00:00:00Z",
        }


class WorkbenchStoreTests(unittest.TestCase):
    def test_seed_update_and_stale_revision(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "workbench.json"
            store = web_server.WorkbenchStore(path)
            initial = store.snapshot()
            self.assertEqual(initial["revision"], 1)
            self.assertEqual(initial["release"]["label"], "demo-candidate")

            updated = store.update(
                {
                    "revision": 1,
                    "release": {"label": "v2-rc1", "commit": "abc123"},
                    "tests": [
                        {
                            "device": "Windows 11",
                            "browser": "Edge",
                            "version": "144",
                            "resolution": "1920x1080",
                            "passRate": 97.5,
                            "defects": 0,
                            "date": "2026-12-19",
                            "release": "v2-rc1",
                        }
                    ],
                    "components": [],
                }
            )
            self.assertEqual(updated["revision"], 2)
            self.assertEqual(updated["tests"][0]["passRate"], 97.5)
            with self.assertRaises(ValueError):
                store.update({"revision": 1, "tests": [], "components": []})
            reloaded = web_server.WorkbenchStore(path).snapshot()
            self.assertEqual(reloaded["revision"], 2)


class ProjectionTests(unittest.TestCase):
    def test_plan_gate_maps_to_requirement_stage(self) -> None:
        detail = {
            "issue": {
                "id": "cm-req00001",
                "title": "Plan",
                "type": "epic",
                "status": "open",
                "priority": 1,
                "labels": ["requirement", "demo"],
            },
            "gates": [{"id": "cm-gate0001", "kind": "human", "title": "Approve plan"}],
            "items": [],
            "deps": [],
        }
        mapped = web_server.map_requirement(detail)
        self.assertEqual(mapped["stage"], "需求")
        self.assertEqual(mapped["statusLabel"], "等待审批")
        self.assertEqual(mapped["priority"], "P0")
        self.assertEqual(mapped["component"], "demo")


class HTTPTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        root = Path(self.directory.name)
        self.store = web_server.WorkbenchStore(root / "workbench.json")
        self.projection = FakeProjection(root / "repo")
        config = {
            "project": "11111111-1111-4111-8111-111111111111",
            "project_name": "demo",
            "aries_url": "https://coordinator.example.ts.net",
            "public_url": "https://coordinator.example.ts.net:9443",
            "index": "web/index.html",
        }
        self.service = web_server.SnapshotService(config, self.store, self.projection)
        self.service.start()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), web_server.make_handler(self.service, self.store, config))
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_port}"

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.service.stop()
        self.directory.cleanup()

    def request(self, path: str, *, method: str = "GET", payload=None, headers=None):
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        data = json.dumps(payload).encode() if payload is not None else None
        request = urllib.request.Request(self.base + path, data=data, method=method, headers=headers or {})
        try:
            with opener.open(request, timeout=5) as response:
                return response.status, response.headers.get_content_type(), response.read()
        except urllib.error.HTTPError as exc:
            try:
                return exc.code, exc.headers.get_content_type(), exc.read()
            finally:
                exc.close()

    def test_frontend_snapshot_and_guarded_workbench_update(self) -> None:
        status, content_type, body = self.request("/")
        self.assertEqual(status, 200)
        self.assertEqual(content_type, "text/html")
        self.assertIn(b"CrewMind \xe5\x8f\x91\xe5\xb8\x83\xe5\xb7\xa5\xe4\xbd\x9c\xe5\x8f\xb0", body)

        status, _, body = self.request("/api/snapshot")
        snapshot = json.loads(body)
        self.assertEqual(status, 200)
        self.assertEqual(snapshot["requirements"][0]["id"], "cm-req00001")
        self.assertEqual(snapshot["agents"][0]["harness"], "dsh")

        status, _, _ = self.request(
            "/api/workbench",
            method="PUT",
            payload={"revision": 1, "release": {"label": "x"}, "tests": [], "components": []},
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(status, 403)

        status, _, body = self.request(
            "/api/workbench",
            method="PUT",
            payload={"revision": 1, "release": {"label": "rc2", "commit": "deadbeef"}, "tests": [], "components": []},
            headers={"Content-Type": "application/json", "X-CrewMind-Action": "workbench-save"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["workbench"]["revision"], 2)

        status, _, body = self.request(
            "/api/workbench",
            method="PUT",
            payload={"revision": 1, "tests": [], "components": []},
            headers={"Content-Type": "application/json", "X-CrewMind-Action": "workbench-save"},
        )
        self.assertEqual(status, 409)
        self.assertEqual(json.loads(body)["error"]["code"], "stale_revision")


if __name__ == "__main__":
    unittest.main()
