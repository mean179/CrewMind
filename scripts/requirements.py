#!/usr/bin/env python3
"""Human-friendly requirement intake, planning, and terminal review."""

from __future__ import annotations

import argparse
import json
import os
import shlex
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from lib.crewmind_py import (
    CrewMindError,
    ROOT,
    RUNTIME,
    aries_env,
    aries_json,
    atomic_write,
    expand_path,
    find_repo,
    invoke_aries,
    parse_aries_config,
    personal_key,
    resolve_aries,
    resolve_tool,
)


ISSUE_ID_RE = r"[a-z][a-z0-9-]*-[a-z0-9]{8}"


@dataclass
class PlanView:
    epic: dict[str, Any]
    children: list[dict[str, Any]]

    @property
    def open_children(self) -> list[dict[str, Any]]:
        return [entry for entry in self.children if entry["issue"].get("status") != "closed"]

    @property
    def pending_gates(self) -> list[dict[str, Any]]:
        gates = self.epic.get("gates", [])
        return [gate for gate in gates if gate.get("kind", "human") == "human"]

    @property
    def plan_gate(self) -> dict[str, Any] | None:
        candidates = self.pending_gates
        preferred = [
            gate
            for gate in candidates
            if "approve" in gate.get("title", "").lower() or "plan" in gate.get("title", "").lower()
        ]
        if preferred:
            return preferred[0]
        if len(candidates) == 1:
            return candidates[0]
        return None


def _human_key(args: argparse.Namespace) -> Path:
    return personal_key(getattr(args, "key", None))


def _create_issue(repo: Path, key: Path, args: list[str]) -> str:
    result = invoke_aries(["create", *args], repo=repo, key=key)
    lines = [line.strip() for line in result.stdout.splitlines() if line.strip()]
    match = None
    for line in reversed(lines):
        import re

        found = re.fullmatch(ISSUE_ID_RE, line)
        if found:
            match = found.group(0)
            break
    if not match:
        raise CrewMindError(f"aries create succeeded but returned no issue ID: {result.stdout.strip()}")
    return match


def cmd_request(args: argparse.Namespace) -> int:
    repo = find_repo(args.repo)
    title = args.title.strip()
    if not title:
        raise CrewMindError("requirement title cannot be empty")
    body = (args.body if args.body is not None else title).strip()
    if not body:
        raise CrewMindError("requirement body cannot be empty")

    if args.dry_run:
        document = {
            "repo": str(repo),
            "title": title,
            "body": body,
            "type": "epic",
            "priority": args.priority,
            "approver": args.approver,
        }
        if args.json:
            print(json.dumps(document, ensure_ascii=False))
        else:
            print(f"dry run: create approval-held epic {title!r} in {repo}")
            print(f"approval gate: {args.approver}")
        return 0

    key = _human_key(args)

    issue_id = _create_issue(
        repo,
        key,
        [
            title,
            "-t",
            "epic",
            "-p",
            str(args.priority),
            "-l",
            "requirement",
            "-l",
            "needs-plan",
            "--body",
            body,
        ],
    )
    detail = aries_json(["show", issue_id], repo=repo, key=key)
    human_gates = [gate for gate in detail.get("gates", []) if gate.get("kind", "human") == "human"]
    if not human_gates:
        gate_id = invoke_aries(
            [
                "gate",
                "add",
                "--blocks",
                issue_id,
                "--approver",
                args.approver,
                "--title",
                f"Approve plan: {title}",
            ],
            repo=repo,
            key=key,
        ).stdout.strip()
        if not gate_id:
            raise CrewMindError("the approval gate was created without an ID")

    if args.json:
        print(json.dumps({"id": issue_id, "repo": str(repo), "held": True}, ensure_ascii=False))
    else:
        print(f"Requirement: {issue_id}  {title}")
        print("State: held for human approval; no child task can be claimed yet.")
        print(f"Next: bin/crewmind plan {issue_id} --repo {repo} --planner codex")
    return 0


def plan_prompt(repo: Path, issue_id: str, feedback: str = "") -> str:
    template_path = ROOT / "prompts" / "split-task-plan.md"
    try:
        template = template_path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise CrewMindError(f"planner prompt is missing: {template_path}") from exc
    prompt = template.replace("<REQUIREMENT_ID>", issue_id)
    header = (
        "# 本次 CrewMind 规划调用\n\n"
        f"- 仓库：`{repo}`\n"
        f"- 需求 Issue ID：`{issue_id}`\n"
        "- 需求已经存在于 Aries。直接用 MCP `show` 读取它，不要要求人类再次粘贴正文。\n"
        "- 只通过 Aries MCP 创建和修改任务，不写实现代码，不认领任务，不通过 gate。\n"
        "- 完成后只输出可审核摘要。\n\n"
        "---\n\n"
    )
    if feedback.strip():
        header += "## 人类修改意见\n\n" + feedback.strip() + "\n\n---\n\n"
    return header + prompt


def _write_prompt(issue_id: str, prompt: str, suffix: str = "plan") -> Path:
    path = Path(os.environ.get("CREWMIND_STATE_DIR", RUNTIME / "state")) / "prompts" / f"{suffix}-{issue_id}.md"
    atomic_write(path, prompt, mode=0o600)
    return path


def _planner_command(planner: str, repo: Path, key: Path, prompt_path: Path, prompt: str) -> tuple[list[str], str | None, dict[str, str]]:
    aries = resolve_aries()
    if planner == "codex":
        binary = resolve_tool("codex")
        if binary is None:
            raise CrewMindError("codex is not installed or not on PATH")
        return (
            [str(binary), "exec", "--sandbox", "read-only", "--cd", str(repo), "-"],
            prompt,
            {"ARIES_KEY_FILE": str(key), "CREWMIND_PLANNER_ISSUE": prompt_path.stem},
        )
    if planner == "claude-code":
        binary = resolve_tool("claude")
        if binary is None:
            raise CrewMindError("claude is not installed or not on PATH")
        return (
            [str(binary), "-p", prompt],
            None,
            {"ARIES_KEY_FILE": str(key)},
        )
    if planner == "dsh":
        binary = resolve_tool("dsh")
        if binary is None:
            raise CrewMindError("dsh is not installed or not on PATH")
        patch_path = prompt_path.with_suffix(".dsh-mcp.yml")
        patch = (
            "- insert:\n"
            "    - id: mcp-aries\n"
            "      name: '@deepseek-ai/dsh-mcp-client'\n"
            "      config:\n"
            "        transport: stdio\n"
            "        serverName: aries\n"
            f"        command: '{str(aries).replace(chr(39), chr(39) * 2)}'\n"
            f"        args: ['-C', '{str(repo).replace(chr(39), chr(39) * 2)}', 'mcp']\n"
            f"        cwd: '{str(repo).replace(chr(39), chr(39) * 2)}'\n"
            "        env:\n"
            "          ARIES_HARNESS: dsh\n"
            f"          ARIES_KEY_FILE: '{str(key).replace(chr(39), chr(39) * 2)}'\n"
        )
        atomic_write(patch_path, patch, mode=0o600)
        return (
            [
                str(binary),
                "--profile",
                "headless",
                "--patch",
                str(patch_path),
                "--permission-mode",
                "workspace-write",
                "--approval-policy",
                "never",
                "-",
            ],
            prompt,
            {"ARIES_KEY_FILE": str(key)},
        )
    raise CrewMindError(f"unsupported planner: {planner}")


def _preflight_planner_setup(repo: Path, key: Path, planner: str) -> None:
    if planner not in {"codex", "claude-code"}:
        return
    result = invoke_aries(
        ["setup", planner, "--check"],
        repo=repo,
        key=key,
        check=False,
        extra_env={"ARIES_HARNESS": planner},
    )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        raise CrewMindError(
            f"{planner} is not configured for Aries: {detail}; run `bin/crewmind setup-agent --harness {planner} --repo {repo} --key {key}`"
        )


def cmd_plan(args: argparse.Namespace) -> int:
    repo = find_repo(args.repo)
    key = _human_key(args)
    detail = aries_json(["show", args.issue], repo=repo, key=key)
    issue = detail.get("issue", {})
    if issue.get("type") != "epic":
        raise CrewMindError(f"{args.issue} is a {issue.get('type', 'unknown')} issue, not a requirement epic")

    feedback = args.feedback or ""
    if args.feedback_file:
        feedback += "\n" + Path(args.feedback_file).read_text(encoding="utf-8")
    prompt = plan_prompt(repo, args.issue, feedback=feedback)
    prompt_path = _write_prompt(args.issue, prompt, suffix="revise" if feedback.strip() else "plan")
    print(f"Planner prompt: {prompt_path}")

    if args.print_prompt:
        print("\n" + prompt)
        return 0
    if not args.planner:
        print("No planner launched. Choose one:")
        print(f"  bin/crewmind plan {args.issue} --repo {repo} --planner codex --key <agent-key>")
        print(f"  bin/crewmind plan {args.issue} --repo {repo} --planner dsh --key <agent-key>")
        print("Or paste the prompt file into an already selected Harness session.")
        return 0

    planner_key_value = args.planner_key or os.environ.get("CREWMIND_PLANNER_KEY")
    if not planner_key_value:
        raise CrewMindError(
            "launching a planner requires --planner-key PATH (or CREWMIND_PLANNER_KEY); "
            "the human key used to read the requirement is never forwarded"
        )
    planner_key = expand_path(planner_key_value)
    if not planner_key.is_file():
        raise CrewMindError(f"planner key not found: {planner_key}")
    _preflight_planner_setup(repo, planner_key, args.planner)
    command, stdin, extra = _planner_command(args.planner, repo, planner_key, prompt_path, prompt)
    print("Launching " + args.planner + ": " + shlex.join(command))
    if args.dry_run:
        return 0
    env = aries_env(planner_key, extra)
    env["ARIES_HARNESS"] = args.planner
    result = subprocess.run(
        command,
        input=stdin,
        cwd=repo,
        env=env,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise CrewMindError(f"{args.planner} planner exited with status {result.returncode}")
    print(f"Planner session finished. Review with: bin/crewmind review {args.issue} --repo {repo}")
    return 0


def load_plan(repo: Path, key: Path, issue_id: str) -> PlanView:
    epic = aries_json(["show", issue_id], repo=repo, key=key)
    listing = aries_json(["list"], repo=repo, key=key)
    children: list[dict[str, Any]] = []
    for summary in listing.get("issues", []):
        if summary.get("parent") != issue_id:
            continue
        children.append(aries_json(["show", summary["id"]], repo=repo, key=key))
    return PlanView(epic=epic, children=children)


def validate_plan(view: PlanView) -> list[str]:
    errors: list[str] = []
    issue = view.epic.get("issue", {})
    if issue.get("type") != "epic":
        errors.append(f"requirement is not an epic ({issue.get('type', 'unknown')})")
    if issue.get("status") == "closed":
        errors.append("requirement is already closed")
    if not view.open_children:
        errors.append("the plan has no open child task")
    for entry in view.open_children:
        child = entry.get("issue", {})
        child_id = child.get("id", "?")
        if not entry.get("items"):
            errors.append(f"{child_id} has no acceptance criteria")
        if child.get("status") == "in_progress":
            errors.append(f"{child_id} is already in progress before plan approval")
    if view.pending_gates and view.plan_gate is None:
        errors.append("multiple human gates hold the epic; select the plan gate explicitly in Aries")
    return errors


def render_plan(view: PlanView) -> str:
    epic_issue = view.epic.get("issue", {})
    lines = [
        f"Requirement {epic_issue.get('id')}  {epic_issue.get('title')}",
        f"  status: {epic_issue.get('status')}   type: {epic_issue.get('type')}",
    ]
    body = (epic_issue.get("body") or "").strip()
    if body:
        lines.extend("  " + line for line in body.splitlines())
    gates = view.pending_gates
    if gates:
        lines.append("  approval gates:")
        for gate in gates:
            approvers = ", ".join(gate.get("approvers") or ["project admins"])
            lines.append(f"    {gate.get('id')}  {gate.get('title')}  approvers={approvers}")
    elif view.epic.get("issue", {}).get("status") != "closed":
        lines.append("  approval gates: open gate already passed (or project workflow has no approval gate)")

    if not view.children:
        lines.append("\n  No child tasks have been created yet.")
        return "\n".join(lines)
    lines.append("\nTasks:")
    for index, entry in enumerate(view.children, 1):
        child = entry["issue"]
        deps = [dep for dep in entry.get("deps", []) if dep.get("from") == child.get("id")]
        blocked_by = ", ".join(dep.get("to", "?") for dep in deps) or "none"
        items = entry.get("items", [])
        lines.append(
            f"  {index}. {child.get('id')}  P{child.get('priority')}  {child.get('status')}  {child.get('title')}"
        )
        lines.append(f"     depends on: {blocked_by}")
        if entry.get("claim"):
            claim = entry["claim"]
            lines.append(f"     claimed by: {claim.get('by')} until {claim.get('expires_at')}")
        if not items:
            lines.append("     acceptance: MISSING")
        else:
            lines.append(f"     acceptance: {len(items)} item(s)")
            for item in items[:3]:
                lines.append(f"       {item.get('n')}. {item.get('text')}")
            if len(items) > 3:
                lines.append(f"       ... {len(items) - 3} more")
    return "\n".join(lines)


def _pick_child(view: PlanView, prompt: str = "Task number or ID: ") -> dict[str, Any]:
    raw = input(prompt).strip()
    if not raw:
        raise CrewMindError("no task selected")
    if raw.isdigit():
        index = int(raw) - 1
        if 0 <= index < len(view.children):
            return view.children[index]
    for entry in view.children:
        if entry.get("issue", {}).get("id") == raw:
            return entry
    raise CrewMindError(f"no listed task matches {raw}")


def _edit_text(initial: str, suffix: str = ".md") -> str:
    editor_value = os.environ.get("VISUAL") or os.environ.get("EDITOR") or "vi"
    editor = shlex.split(editor_value)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=suffix, delete=False) as handle:
        handle.write(initial)
        temporary = Path(handle.name)
    try:
        result = subprocess.run([*editor, str(temporary)], check=False)
        if result.returncode != 0:
            raise CrewMindError(f"editor exited with status {result.returncode}")
        return temporary.read_text(encoding="utf-8").rstrip("\n") + "\n"
    finally:
        temporary.unlink(missing_ok=True)


def _edit_task(repo: Path, key: Path, entry: dict[str, Any]) -> None:
    issue = entry["issue"]
    while True:
        print(
            f"\nEdit {issue['id']}: {issue['title']}  (P{issue['priority']}, {issue['status']})\n"
            "  t title   p priority   b body   a acceptance   q back"
        )
        choice = input("edit> ").strip().lower()
        if choice in {"q", ""}:
            return
        if choice == "t":
            value = input("New title: ").strip()
            if value:
                invoke_aries(["update", issue["id"], "--title", value], repo=repo, key=key)
        elif choice == "p":
            value = input("Priority 0-4: ").strip()
            if value not in {str(number) for number in range(5)}:
                print("Priority must be 0 through 4.", file=sys.stderr)
                continue
            invoke_aries(["update", issue["id"], "-p", value], repo=repo, key=key)
        elif choice == "b":
            value = _edit_text(issue.get("body") or "")
            invoke_aries(["update", issue["id"], "--body", "-"], repo=repo, key=key, input_text=value)
        elif choice == "a":
            value = _edit_text(issue.get("acceptance") or "- ")
            invoke_aries(["update", issue["id"], "--acceptance", "-"], repo=repo, key=key, input_text=value)
        else:
            print("Unknown edit action.", file=sys.stderr)
            continue
        refreshed = aries_json(["show", issue["id"]], repo=repo, key=key)
        entry.clear()
        entry.update(refreshed)
        issue = entry["issue"]
        print("Updated.")


def _add_task(repo: Path, key: Path, epic_id: str) -> None:
    title = input("New task title: ").strip()
    if not title:
        raise CrewMindError("task title cannot be empty")
    body = _edit_text("## Goal\n\n## Deliverable\n\n## Out of scope\n\n## Verification\n")
    acceptance = _edit_text("- The deliverable is complete and verified\n")
    issue_id = _create_issue(
        repo,
        key,
        [
            title,
            "-t",
            "task",
            "-p",
            "2",
            "--parent",
            epic_id,
            "-l",
            "review-added",
            "--body",
            body,
            "--acceptance",
            acceptance,
        ],
    )
    print(f"Created {issue_id}.")


def _change_dependency(repo: Path, key: Path, view: PlanView) -> None:
    if len(view.children) < 2:
        print("Add at least two tasks before defining a dependency.")
        return
    print("Choose the downstream task (the task that depends on another):")
    downstream = _pick_child(view)
    print("Choose the upstream task (it must finish first):")
    upstream = _pick_child(view)
    action = input("add or remove dependency? [add]: ").strip().lower() or "add"
    if action not in {"add", "remove"}:
        raise CrewMindError("dependency action must be add or remove")
    invoke_aries(
        ["dep", action, downstream["issue"]["id"], upstream["issue"]["id"], "--type", "blocks"],
        repo=repo,
        key=key,
    )
    print(f"Dependency {action}: {downstream['issue']['id']} -> {upstream['issue']['id']}")


def approve_plan(repo: Path, key: Path, view: PlanView, reason: str, *, confirm: bool) -> bool:
    errors = validate_plan(view)
    if errors:
        print("The plan is not ready for approval:", file=sys.stderr)
        for error in errors:
            print(f"  - {error}", file=sys.stderr)
        return False
    gate = view.plan_gate
    if gate is None:
        print("No pending human approval gate holds this requirement; it may already be approved.", file=sys.stderr)
        return False
    if confirm:
        released = len(view.open_children)
        answer = input(f"Approve {gate['id']} and release {released} task(s)? [y/N]: ").strip().lower()
        if answer not in {"y", "yes"}:
            print("Not approved.")
            return False
    invoke_aries(["gate", "pass", gate["id"], "--reason", reason], repo=repo, key=key)
    print(f"Approved {gate['id']}; {len(view.open_children)} task(s) can now be claimed.")
    print("Agents should run `prime` and then `start` a ready task.")
    return True


def cmd_approve(args: argparse.Namespace) -> int:
    repo = find_repo(args.repo)
    key = _human_key(args)
    view = load_plan(repo, key, args.issue)
    print(render_plan(view))
    if args.dry_run:
        errors = validate_plan(view)
        if errors:
            for error in errors:
                print(f"blocked: {error}", file=sys.stderr)
            return 1
        print("dry run: approval would pass " + (view.plan_gate or {}).get("id", "no gate"))
        return 0
    return 0 if approve_plan(repo, key, view, args.reason, confirm=False) else 1


def cmd_review(args: argparse.Namespace) -> int:
    repo = find_repo(args.repo)
    key = _human_key(args)
    view = load_plan(repo, key, args.issue)
    if args.summary:
        print(render_plan(view))
        return 0
    if not sys.stdin.isatty():
        raise CrewMindError("review is interactive; use --summary and `crewmind approve` here")
    while True:
        print("\n" + render_plan(view))
        print(
            "\nActions: [a]pprove  [e]dit task  [n]ew task  [d]ependency  "
            "[x] remove task  [r]evise with planner  [q]uit"
        )
        action = input("review> ").strip().lower()
        if action in {"q", "quit", ""}:
            return 0
        try:
            if action in {"a", "approve"}:
                if approve_plan(repo, key, view, "approved during CrewMind review", confirm=True):
                    return 0
                view = load_plan(repo, key, args.issue)
            elif action in {"e", "edit"}:
                if view.children:
                    _edit_task(repo, key, _pick_child(view))
                else:
                    print("No task to edit.")
                view = load_plan(repo, key, args.issue)
            elif action in {"n", "new"}:
                _add_task(repo, key, args.issue)
                view = load_plan(repo, key, args.issue)
            elif action in {"d", "dep", "dependency"}:
                _change_dependency(repo, key, view)
                view = load_plan(repo, key, args.issue)
            elif action in {"x", "remove"}:
                if not view.children:
                    print("No task to remove.")
                    continue
                entry = _pick_child(view)
                child_id = entry["issue"]["id"]
                answer = input(f"Close {child_id} during review? Type yes: ").strip().lower()
                if answer == "yes":
                    invoke_aries(
                        ["close", child_id, "--force", "--reason", "Removed during CrewMind plan review"],
                        repo=repo,
                        key=key,
                    )
                view = load_plan(repo, key, args.issue)
            elif action in {"r", "revise"}:
                feedback = _edit_text("# Requested plan changes\n\n")
                prompt = plan_prompt(repo, args.issue, feedback=feedback)
                path = _write_prompt(args.issue, prompt, suffix="revise")
                print(f"Revision prompt written to {path}.")
                print(f"Run: bin/crewmind plan {args.issue} --repo {repo} --planner codex --planner-key <agent-key>")
            else:
                print("Unknown action.", file=sys.stderr)
        except CrewMindError as exc:
            print(f"Action failed: {exc}", file=sys.stderr)
            try:
                view = load_plan(repo, key, args.issue)
            except CrewMindError:
                pass


def add_repo_key(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--repo", help="repository containing .aries.yaml (defaults to current checkout)")
    parser.add_argument("--key", help="human private key (defaults to ARIES_KEY_FILE or the local admin key)")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="crewmind requirements")
    sub = parser.add_subparsers(dest="command", required=True)

    request = sub.add_parser("request", help="record a requirement as an epic held for human approval")
    request.add_argument("title")
    request.add_argument("--body", help="full requirement text (defaults to the title)")
    request.add_argument("-p", "--priority", type=int, default=2, choices=range(5))
    request.add_argument("--approver", default="@admins")
    request.add_argument("--dry-run", action="store_true")
    request.add_argument("--json", action="store_true", help=argparse.SUPPRESS)
    add_repo_key(request)
    request.set_defaults(func=cmd_request)

    plan = sub.add_parser("plan", help="prepare or launch a Planner Harness for an epic")
    plan.add_argument("issue")
    plan.add_argument("--planner", choices=("claude-code", "codex", "dsh"))
    plan.add_argument("--planner-key", help="Agent private key exclusively for the Planner Harness")
    plan.add_argument("--feedback", help="extra revision instructions for the Planner")
    plan.add_argument("--feedback-file", help="file containing revision instructions")
    plan.add_argument("--print-prompt", action="store_true")
    plan.add_argument("--dry-run", action="store_true", help="show the launch command without running the planner")
    add_repo_key(plan)
    plan.set_defaults(func=cmd_plan)

    review = sub.add_parser("review", help="interactively inspect and approve a requirement plan")
    review.add_argument("issue")
    review.add_argument("--summary", action="store_true", help="print read-only output without opening a menu")
    add_repo_key(review)
    review.set_defaults(func=cmd_review)

    approve = sub.add_parser("approve", help="validate a plan and pass its human approval gate")
    approve.add_argument("issue")
    approve.add_argument("--reason", default="approved after CrewMind plan review")
    approve.add_argument("--dry-run", action="store_true")
    add_repo_key(approve)
    approve.set_defaults(func=cmd_approve)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.func(args))
    except CrewMindError as exc:
        print(f"crewmind: error: {exc}", file=sys.stderr)
        return 1
    except EOFError:
        print("\ncrewmind: input ended", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\ncrewmind: cancelled", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
