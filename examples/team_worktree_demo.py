"""Run a real-model teammate against a disposable Git fixture and verify the outcome."""

import ast
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from time import monotonic, sleep


PROJECT = Path(__file__).resolve().parents[1]
SOURCE = "def add(left, right):\n    return left - right\n"
EXPECTED_TREE = ast.dump(ast.parse(SOURCE.replace("left - right", "left + right")))
TEST = """\
import unittest
from pathlib import Path
from calculator import add

print(f"TEST_CWD={Path.cwd().resolve()}", flush=True)


class CalculatorTests(unittest.TestCase):
    def test_add_positive_numbers(self):
        self.assertEqual(add(2, 3), 5)

    def test_add_negative_number(self):
        self.assertEqual(add(-2, 3), 1)
"""
TEST_COMMAND = "python -B -m unittest -v"
TEAMMATE = "calculator-fixer"
WORKTREE = "calculator-fix"


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def git(workspace, *args):
    return subprocess.run(
        ["git", *args], cwd=workspace, check=True, capture_output=True,
        encoding="utf-8", errors="replace", timeout=30,
    ).stdout.rstrip("\r\n")


def create_fixture(workspace):
    workspace.mkdir()
    (workspace / "calculator.py").write_text(SOURCE, encoding="utf-8", newline="\n")
    (workspace / "test_calculator.py").write_text(TEST, encoding="utf-8", newline="\n")
    (workspace / ".gitignore").write_text("/.tasks/\n/.worktrees/\n/.mailboxes/\n", encoding="utf-8", newline="\n")
    git(workspace, "init", "-q", "-b", "main")
    git(workspace, "-c", "core.autocrlf=false", "add", ".")
    git(workspace, "-c", "user.name=Team Demo", "-c", "user.email=demo@example.invalid",
        "-c", "commit.gpgsign=false", "commit", "-qm", "Add calculator fixture")


def run_teammate(workspace, evidence):
    # m-agent binds its workspace when the settings module is first imported.
    from agent import config, hooks, worktrees
    from agent.permissions import confirmation_input
    from agent.team import AgentTeam
    from agent.tools import tasks
    from agent.tools.files import safe_path

    config.client = config.client.with_options(timeout=30.0, max_retries=0)
    evidence["model"] = config.MODEL
    task_id = json.loads(tasks.create_task("Fix calculator addition"))["id"]
    evidence["task_id"] = task_id
    created = worktrees.create_worktree(WORKTREE, task_id)
    require(created.startswith("Worktree "), created)
    worktree = worktrees.worktree_path(WORKTREE)
    evidence["worktree"] = str(worktree)
    events = evidence["tool_events"]
    denied = evidence["denied_tool_calls"] = []

    def deny(block, reason):
        denied.append({"tool": block.name, "path": block.input.get("path"), "reason": reason})
        return reason

    def fixture_guard(block):
        args = block.input
        if block.name == "bash" and args == {"command": TEST_COMMAND}:
            if safe_path("calculator.py").parent == worktree:
                return None
            return deny(block, "Claim the task before running the test command.")
        if block.name in {"claim_task", "complete_task"} and args == {"task_id": task_id}:
            return None
        if block.name == "list_tasks" and not args:
            return None
        if block.name in {"read_file", "write_file"}:
            requested = args.get("path")
            path = (worktree / requested).resolve() if isinstance(requested, str) else None
            if block.name == "read_file" and path in {worktree / "calculator.py", worktree / "test_calculator.py"}:
                return None
            if block.name == "write_file" and path == worktree / "calculator.py" and safe_path("calculator.py") == path:
                # Only the fixture's small correction may be executed by the fixed test command.
                try:
                    if ast.dump(ast.parse(args.get("content", ""))) == EXPECTED_TREE:
                        return None
                except (SyntaxError, TypeError, ValueError):
                    pass
                return deny(block, "Keep def add(left, right) and change only its return expression.")
            return deny(block, "Use the bare path calculator.py after claiming the task. Do not prefix a directory.")
        return deny(block, "This demo only permits the assigned task, fixture files and exact test command.")

    def record_tool(block, output):
        events.append({"tool": block.name, "tool_use_id": block.id, "output": output})
        print(f"{block.name} → {output.splitlines()[0]}", flush=True)

    prompt = (
        f"Claim task {task_id} using claim_task before file or Bash operations. "
        f"Then run bash with command exactly '{TEST_COMMAND}' to reproduce the failure. "
        'After seeing the failure, call read_file with {"path":"calculator.py"} and fix its addition. '
        "Use write_file with the exact bare path calculator.py and keep def add(left, right). "
        "The runtime already switches to the assigned worktree. Do not add any directory prefix. "
        f"Run exactly '{TEST_COMMAND}' again and check exit code 0. "
        f"Use complete_task on {task_id} only after the test passes, then return a final summary. "
        "Use only the two fixture files and that exact Bash command."
    )
    team = AgentTeam(workspace / ".mailboxes")
    hooks.HOOKS["PreToolUse"].insert(0, fixture_guard)
    hooks.register_hook("PostToolUse", record_tool)
    # Only the fixture guard's exact Bash command and constrained file edit reach confirmation.
    token = confirmation_input.set(lambda _: "y")
    try:
        started = team.spawn_teammate_thread(TEAMMATE, "calculator maintainer", prompt)
        require(started.startswith("Started teammate "), started)
        print(started, flush=True)
        deadline = monotonic() + 190
        while monotonic() < deadline:
            team.service_next_tool_request()
            for message in team.consume_lead_inbox():
                if message["from"] == TEAMMATE and message["type"] == "result":
                    evidence["teammate_report"] = message["content"]
                    task = json.loads(tasks.get_task(task_id))
                    evidence["task"] = task
                    require(task["status"] == "completed", f"Teammate stopped before completing the task: {message['content']}")
                    require(task["owner"] == TEAMMATE and task["worktree"] == WORKTREE, "Task owner or worktree mismatch")
                    return worktree
            sleep(0.05)
        raise RuntimeError("Timed out waiting for the teammate report")
    finally:
        team.close()
        confirmation_input.reset(token)
        hooks.HOOKS["PreToolUse"].remove(fixture_guard)
        hooks.HOOKS["PostToolUse"].remove(record_tool)


def verify(workspace, worktree, initial_head, evidence):
    expected = [
        ("claim_task", "Claimed "), ("bash", "Error: Command exited with code 1."),
        ("write_file", "Wrote "), ("bash", "Success: Command exited with code 0."),
        ("complete_task", "Completed "),
    ]
    remaining = iter(evidence["tool_events"])
    for tool, prefix in expected:
        event = next((item for item in remaining if item["tool"] == tool and item["output"].startswith(prefix)), None)
        require(event is not None, f"Missing ordered tool evidence: {tool} / {prefix}")
        if tool == "bash":
            require(f"TEST_CWD={worktree}" in event["output"].splitlines(), "Teammate tests ran outside the bound worktree")

    for name, directory, expected_exit in [("main", workspace, 1), ("worktree", worktree, 0)]:
        result = subprocess.run(
            [sys.executable, "-B", "-m", "unittest", "-v"], cwd=directory,
            capture_output=True, encoding="utf-8", errors="replace", timeout=20,
        )
        evidence[f"{name}_test_exit"] = result.returncode
        evidence[f"{name}_test_output"] = result.stdout + result.stderr
        require(result.returncode == expected_exit, f"Unexpected independent {name} test exit code: {result.returncode}")

    evidence["main_status"] = git(workspace, "status", "--porcelain=v1", "--untracked-files=all")
    evidence["main_head_unchanged"] = git(workspace, "rev-parse", "HEAD") == initial_head
    evidence["main_source_unchanged"] = (workspace / "calculator.py").read_bytes() == SOURCE.encode()
    evidence["worktree_status"] = git(worktree, "status", "--porcelain=v1", "--untracked-files=all")
    evidence["worktree_branch"] = git(worktree, "branch", "--show-current")
    evidence["worktree_diff"] = git(worktree, "diff", "HEAD", "--", "calculator.py")
    require(not evidence["main_status"] and evidence["main_head_unchanged"] and evidence["main_source_unchanged"],
            "Main workspace changed")
    require(evidence["worktree_status"] == " M calculator.py" and evidence["worktree_branch"] == f"wt/{WORKTREE}",
            "Unexpected worktree changes or branch")


def main():
    from dotenv import load_dotenv

    load_dotenv(PROJECT / ".env", override=True)
    sys.path.insert(0, str(PROJECT))
    run_dir = Path(tempfile.mkdtemp(prefix="m-agent-team-demo-")).resolve()
    workspace = run_dir / "repo"
    report_path = run_dir / "report.json"
    evidence = {"workspace": str(workspace), "tool_events": [], "passed": False}
    override = run_dir / "demo.yaml"
    override.write_text("features:\n  compaction: false\ntools:\n  teammate_disabled: [send_message, submit_plan]\n",
                        encoding="utf-8")
    os.environ["M_AGENT_CONFIG"] = str(override)
    os.environ["PATH"] = str(Path(sys.executable).parent) + os.pathsep + os.environ.get("PATH", "")
    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
    print(f"Demo directory: {run_dir}", flush=True)
    original_dir = Path.cwd()
    try:
        create_fixture(workspace)
        initial_head = git(workspace, "rev-parse", "HEAD")
        os.chdir(workspace)
        worktree = run_teammate(workspace, evidence)
        verify(workspace, worktree, initial_head, evidence)
        evidence["passed"] = True
        print("Verified: teammate tests failed then passed, and main workspace stayed clean.", flush=True)
    except Exception as exc:
        evidence["error"] = str(exc)
        raise
    finally:
        os.chdir(original_dir)
        report_path.write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"Report: {report_path}", flush=True)


if __name__ == "__main__":
    main()
