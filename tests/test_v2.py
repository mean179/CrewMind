from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import onboarding  # noqa: E402
import requirements  # noqa: E402
from lib import crewmind_py  # noqa: E402


class PublicKeyTests(unittest.TestCase):
    def test_accepts_a_clean_ed25519_key(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            key = Path(directory) / "member"
            subprocess.run(
                ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key), "-C", "member@crewmind"],
                check=True,
            )
            text, fingerprint = onboarding.one_line_public_key(Path(str(key) + ".pub").read_text())
        self.assertTrue(text.startswith("ssh-ed25519 "))
        self.assertRegex(fingerprint, r"^SHA256:")

    def test_rejects_options_and_multiple_keys(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            key = Path(directory) / "member"
            subprocess.run(
                ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key), "-C", "member@crewmind"],
                check=True,
            )
            public = Path(str(key) + ".pub").read_text().strip()
        with self.assertRaises(crewmind_py.CrewMindError):
            onboarding.one_line_public_key("command=\"/bin/sh\" " + public)
        with self.assertRaises(crewmind_py.CrewMindError):
            onboarding.one_line_public_key(public + "\n" + public)


class InviteExchangeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        self.keys: list[str] = []
        for name in ("one", "two"):
            key = self.root / name
            subprocess.run(
                ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key), "-C", name],
                check=True,
            )
            self.keys.append(Path(str(key) + ".pub").read_text().strip())

        token = "a" * 43
        expires = datetime.now(timezone.utc) + timedelta(minutes=10)
        public = onboarding.invitation_document(
            server_url="https://coordinator.example.ts.net",
            project="11111111-1111-4111-8111-111111111111",
            project_name="demo",
            principal="agent-demo",
            owner="human-admin",
            harness="dsh",
            expires_at=expires,
        )
        self.calls: list[str] = []

        def enroll(_public_key: str, fingerprint: str) -> dict[str, object]:
            self.calls.append(fingerprint)
            return {
                "principal": "agent-demo",
                "kind": "agent",
                "owner": "human-admin",
                "fingerprint": fingerprint,
            }

        self.session = onboarding.InviteSession(
            onboarding.Invitation(token=token, public=public), enroll, expires
        )
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), onboarding.make_invite_handler(self.session))
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.url = f"http://127.0.0.1:{self.server.server_port}/invite/{token}"

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.directory.cleanup()

    def request(self, url: str, payload: dict[str, str] | None = None) -> tuple[int, dict[str, object]]:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        data = json.dumps(payload).encode() if payload is not None else None
        headers = {"Content-Type": "application/json"} if payload is not None else {}
        request = urllib.request.Request(url, data=data, headers=headers)
        try:
            with opener.open(request, timeout=5) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as exc:
            try:
                return exc.code, json.loads(exc.read())
            finally:
                exc.close()

    def test_get_describes_without_consuming(self) -> None:
        status, document = self.request(self.url)
        self.assertEqual(status, 200)
        self.assertEqual(document["principal"], "agent-demo")
        self.assertEqual(document["harness"], "dsh")
        self.assertNotIn("public_key", document)

    def test_redeem_is_idempotent_for_same_key_and_single_use_for_others(self) -> None:
        status, result = self.request(self.url, {"public_key": self.keys[0]})
        self.assertEqual(status, 200)
        self.assertTrue(result["ok"])
        self.assertTrue(result["created"])
        status, again = self.request(self.url, {"public_key": self.keys[0]})
        self.assertEqual(status, 200)
        self.assertFalse(again["created"])
        status, refused = self.request(self.url, {"public_key": self.keys[1]})
        self.assertEqual(status, 409)
        self.assertEqual(refused["error"]["code"], "already_redeemed")
        self.assertEqual(len(self.calls), 1)


class ConfigTests(unittest.TestCase):
    def test_write_and_validate_aries_config(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            subprocess.run(["git", "-C", directory, "init", "-q"], check=True)
            subprocess.run(["git", "-C", directory, "remote", "add", "origin", "https://github.com/example/demo.git"], check=True)
            wrote = onboarding.write_aries_config(
                repo,
                "11111111-1111-4111-8111-111111111111",
                "https://coordinator.example.ts.net",
            )
            self.assertTrue(wrote)
            parsed = crewmind_py.parse_aries_config(repo / ".aries.yaml")
            self.assertEqual(parsed["project"], "11111111-1111-4111-8111-111111111111")
            self.assertEqual(parsed["server_url"], "https://coordinator.example.ts.net")
            self.assertEqual(parsed["forge_kind"], "github")
            self.assertFalse(
                onboarding.write_aries_config(
                    repo,
                    "11111111-1111-4111-8111-111111111111",
                    "https://coordinator.example.ts.net",
                )
            )
            with self.assertRaises(crewmind_py.CrewMindError):
                onboarding.write_aries_config(
                    repo,
                    "22222222-2222-4222-8222-222222222222",
                    "https://coordinator.example.ts.net",
                )

    def test_dsh_merge_is_marked_and_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "profiles"
            profile = root / "dsh-tui" / "cordis.patch.yml"
            profile.parent.mkdir(parents=True)
            profile.write_text("# user profile\n- insert:\n    - id: other\n", encoding="utf-8")
            block = onboarding.dsh_patch_text(
                Path("/tmp/demo repo"),
                Path("/home/alice/.ssh/key'one"),
                Path("/opt/crewmind/aries"),
            )
            changed, skipped = onboarding.configure_dsh(
                Path("/tmp/demo repo"),
                Path("/home/alice/.ssh/key'one"),
                Path("/opt/crewmind/aries"),
                root,
            )
            self.assertEqual(changed, [profile])
            self.assertEqual(skipped, [])
            first = profile.read_text(encoding="utf-8")
            self.assertIn("# BEGIN crewmind:aries", first)
            self.assertIn("mcp-aries", first)
            self.assertIn("/home/alice/.ssh/key''one", first)

            # The public helper accepts a block so the test does not need a
            # real Aries binary; configure_dsh's own first write is checked
            # above for its profile discovery.
            second = onboarding.merge_dsh_profile(profile, block)
            self.assertEqual(second, first)

            manual = root / "web" / "cordis.patch.yml"
            manual.parent.mkdir(parents=True)
            original = "- insert:\n    - id: mcp-aries\n      name: custom\n"
            manual.write_text(original, encoding="utf-8")
            with self.assertRaises(crewmind_py.CrewMindError):
                onboarding.merge_dsh_profile(manual, block)


class JoinIntegrationTests(unittest.TestCase):
    def test_join_enrolls_writes_config_and_runs_harness_setup(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repo = root / "demo"
            repo.mkdir()
            subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
            fake = root / "bin"
            fake.mkdir()
            fake_aries = fake / "aries"
            fake_aries.write_text(
                "#!/bin/sh\n"
                "case \" $* \" in\n"
                "  *' whoami '*) echo agent-demo ;;\n"
                "  *' ready '*) ;;\n"
                "  *' setup '*) ;;\n"
                "  *) ;;\n"
                "esac\n"
                "exit 0\n",
                encoding="utf-8",
            )
            fake_aries.chmod(0o755)
            fake_codex = fake / "codex"
            fake_codex.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            fake_codex.chmod(0o755)

            token = "b" * 43
            expires = datetime.now(timezone.utc) + timedelta(minutes=10)
            public = onboarding.invitation_document(
                server_url="http://127.0.0.1:9",
                project="11111111-1111-4111-8111-111111111111",
                project_name="demo",
                principal="agent-demo",
                owner="human-admin",
                harness="codex",
                expires_at=expires,
            )

            def enroll(_public_key: str, fingerprint: str) -> dict[str, object]:
                return {
                    "principal": "agent-demo",
                    "kind": "agent",
                    "owner": "human-admin",
                    "fingerprint": fingerprint,
                }

            session = onboarding.InviteSession(
                onboarding.Invitation(token=token, public=public), enroll, expires
            )
            server = ThreadingHTTPServer(("127.0.0.1", 0), onboarding.make_invite_handler(session))
            server.daemon_threads = True
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                url = f"http://127.0.0.1:{server.server_port}/invite/{token}"
                env = os.environ.copy()
                env.update(
                    {
                        "CREWMIND_ARIES_BIN": str(fake_aries),
                        "PATH": f"{fake}:{env.get('PATH', '/usr/bin:/bin')}",
                    }
                )
                result = subprocess.run(
                    [
                        sys.executable,
                        str(ROOT / "scripts" / "onboarding.py"),
                        "join",
                        url,
                        "--repo",
                        str(repo),
                        "--key",
                        str(root / "member_ed25519"),
                    ],
                    text=True,
                    capture_output=True,
                    check=False,
                    env=env,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                config = crewmind_py.parse_aries_config(repo / ".aries.yaml")
                self.assertEqual(config["project"], "11111111-1111-4111-8111-111111111111")
                self.assertTrue((root / "member_ed25519").is_file())
                self.assertRegex(session.fingerprint, r"^SHA256:")
                self.assertIn("Joined demo as agent-demo", result.stdout)
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=2)


class PlanTests(unittest.TestCase):
    def test_prompt_contains_issue_and_feedback(self) -> None:
        prompt = requirements.plan_prompt(
            Path("/tmp/demo"),
            "cm-abcdefgh",
            "Keep the tasks independent.",
        )
        self.assertIn("cm-abcdefgh", prompt)
        self.assertIn("Keep the tasks independent.", prompt)
        self.assertIn("不要认领任务", prompt)

    def test_validation_and_rendering(self) -> None:
        epic = {
            "issue": {
                "id": "cm-epic0001",
                "title": "Add login",
                "type": "epic",
                "status": "open",
                "body": "Users can sign in.",
                "priority": 2,
            },
            "gates": [
                {
                    "id": "cm-gate0001",
                    "kind": "human",
                    "title": "Approve plan: Add login",
                    "approvers": ["@admins"],
                }
            ],
        }
        child = {
            "issue": {
                "id": "cm-task0001",
                "title": "Add callback",
                "type": "task",
                "status": "open",
                "priority": 1,
            },
            "items": [{"n": 1, "text": "Callback verifies state"}],
            "deps": [],
        }
        view = requirements.PlanView(epic=epic, children=[child])
        self.assertEqual(requirements.validate_plan(view), [])
        rendered = requirements.render_plan(view)
        self.assertIn("cm-task0001", rendered)
        self.assertIn("Approve plan", rendered)

        empty = requirements.PlanView(epic=epic, children=[])
        self.assertIn("no open child task", " ".join(requirements.validate_plan(empty)))


class RequirementIntegrationTests(unittest.TestCase):
    def test_request_creates_gate_and_approve_passes_it(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repo = root / "repo"
            repo.mkdir()
            (repo / ".aries.yaml").write_text(
                "project: 11111111-1111-4111-8111-111111111111\n"
                "server:\n"
                "  url: https://coordinator.example.ts.net\n",
                encoding="utf-8",
            )
            key = root / "human_key"
            key.write_text("test key", encoding="utf-8")
            log = root / "calls.log"
            state = root / "gate.exists"
            fake = root / "aries"
            fake.write_text(
                f"#!{sys.executable}\n"
                "import json, sys\n"
                "from pathlib import Path\n"
                f"log = Path({str(log)!r})\n"
                f"state = Path({str(state)!r})\n"
                "args = sys.argv[1:]\n"
                "with log.open('a', encoding='utf-8') as out: out.write(json.dumps(args) + '\\n')\n"
                "while '-C' in args:\n"
                "    i = args.index('-C'); del args[i:i+2]\n"
                "if args and args[0] == '--json': args = args[1:]\n"
                "cmd = args[0] if args else ''\n"
                "epic = {'issue': {'id':'cm-req00001','title':'Demo requirement','type':'epic','status':'open','priority':2,'body':'Demo'}, 'gates': []}\n"
                "if state.exists(): epic['gates'] = [{'id':'cm-gate0001','kind':'human','title':'Approve plan: Demo requirement','approvers':['@admins']}]\n"
                "child = {'issue': {'id':'cm-task0001','title':'Implement it','type':'task','status':'open','priority':2,'parent':'cm-req00001'}, 'items':[{'n':1,'text':'Verified'}], 'deps':[]}\n"
                "if cmd == 'create': print('cm-req00001')\n"
                "elif cmd == 'show' and args[1] == 'cm-req00001': print(json.dumps(epic))\n"
                "elif cmd == 'show' and args[1] == 'cm-task0001': print(json.dumps(child))\n"
                "elif cmd == 'list': print(json.dumps({'issues':[{'id':'cm-task0001','parent':'cm-req00001'}]}))\n"
                "elif cmd == 'gate' and len(args) > 1 and args[1] == 'add': state.write_text('yes'); print('cm-gate0001')\n"
                "elif cmd == 'gate' and len(args) > 1 and args[1] == 'pass': pass\n"
                "else: sys.exit(0)\n",
                encoding="utf-8",
            )
            fake.chmod(0o755)
            env = os.environ.copy()
            env["CREWMIND_ARIES_BIN"] = str(fake)
            base = [sys.executable, str(ROOT / "scripts" / "requirements.py")]
            result = subprocess.run(
                [*base, "request", "Demo requirement", "--repo", str(repo), "--key", str(key)],
                text=True,
                capture_output=True,
                check=False,
                env=env,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("cm-req00001", result.stdout)
            self.assertTrue(state.exists())

            result = subprocess.run(
                [*base, "approve", "cm-req00001", "--repo", str(repo), "--key", str(key)],
                text=True,
                capture_output=True,
                check=False,
                env=env,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("Approved cm-gate0001", result.stdout)
            calls = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
            self.assertTrue(
                any("gate" in call and call[call.index("gate") + 1] == "pass" for call in calls if "gate" in call)
            )


if __name__ == "__main__":
    unittest.main()
