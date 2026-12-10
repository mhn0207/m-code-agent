import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from textwrap import dedent

import yaml


PROJECT_DIR = Path(__file__).resolve().parent.parent
MODEL_STUB = """
from types import SimpleNamespace
from unittest.mock import Mock, patch

import dotenv
from anthropic.types import TextBlock, ToolUseBlock

dotenv.load_dotenv = Mock()

def call(tool_name, **arguments):
    return ToolUseBlock(type="tool_use", name=tool_name, id=tool_name, input=arguments)

def response(*calls):
    return SimpleNamespace(
        stop_reason="tool_use" if calls else "end_turn",
        content=list(calls) if calls else [TextBlock(type="text", text="done")],
    )

class Model:
    def __init__(self, *batches):
        self.responses = iter([*(response(*batch) for batch in batches), response()])
        self.tools = []
        self.histories = []
        self.messages = SimpleNamespace(create=self.create)
        self.prompts = []
        self.max_tokens = []

    def with_options(self, **options):
        return self

    def create(self, *, tools, messages, system, max_tokens, **kwargs):
        self.tools.append({tool["name"]: tool for tool in tools})
        self.histories.append(list(messages))
        self.prompts.append(system)
        self.max_tokens.append(max_tokens)
        return next(self.responses)

    def results(self, request):
        return {
            block["tool_use_id"]: block["content"]
            for message in self.histories[request] if isinstance(message["content"], list)
            for block in message["content"]
            if isinstance(block, dict) and block.get("type") == "tool_result"
        }
"""


class SettingsTests(unittest.TestCase):
    def run_in_workspace(self, code, overrides=None, *, expect_error=None):
        # Each CLI loads settings once. A subprocess exercises startup and keeps
        # config state, workspace data and authentication isolated from other tests.
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory).resolve()
            environment = os.environ.copy()
            for name in ("M_AGENT_CONFIG", "ANTHROPIC_BASE_URL", "FALLBACK_MODEL_ID", "ANTHROPIC_AUTH_TOKEN"):
                environment.pop(name, None)
            environment.update(
                PYTHONPATH=str(PROJECT_DIR),
                PYTHONIOENCODING="utf-8",
                ANTHROPIC_API_KEY="unused-test-key",
                MODEL_ID="fake-model",
            )
            if overrides is not None:
                path = workspace / "test-config.yaml"
                path.write_text(yaml.safe_dump(overrides), encoding="utf-8")
                environment["M_AGENT_CONFIG"] = path.name
            result = subprocess.run(
                [sys.executable, "-c", MODEL_STUB + dedent(code)], cwd=workspace, env=environment,
                text=True, encoding="utf-8", capture_output=True, timeout=30,
            )
            output = result.stdout + result.stderr
            if expect_error is None:
                self.assertEqual(result.returncode, 0, output)
            else:
                self.assertNotEqual(result.returncode, 0, output)
                self.assertIn(expect_error, output)

    def test_disabled_features_and_tools_are_unavailable_at_dispatch(self):
        features = "memory compaction background scheduler team skills todos tasks worktrees mcp"
        self.run_in_workspace("""
            import main
            from agent import loop
            from agent.hooks import HOOKS, permission_hook

            stale_calls = (
                call("bash", command="echo disabled", run_in_background=True), call("task"),
                call("compact"), call("todo_write"), call("load_skill"), call("create_task"),
                call("create_worktree"), call("schedule_cron"), call("spawn_teammate"),
                call("connect_mcp"), call("mcp__docs__search"),
            )
            model = Model(stale_calls, stale_calls, stale_calls)
            side_effects = Mock()
            with (
                patch.object(loop, "client", model),
                patch.object(loop, "pre_tool_use", side_effect=AssertionError("unavailable tool entered permissions")),
                patch.object(loop, "tool_result_budget", side_effect=AssertionError("compaction ran")),
                patch.object(loop, "query_memory", side_effect=AssertionError("memory was queried")),
            ):
                assert loop.agent_loop(
                    [{"role": "user", "content": "go"}],
                    background=side_effects, scheduler=side_effects, team=side_effects, mcp=side_effects,
                ) == "done"
            assert not side_effects.mock_calls
            assert loop.memory_store is None
            assert HOOKS == {"UserPromptSubmit": [], "PreToolUse": [permission_hook], "PostToolUse": [], "Stop": []}
            assert model.tools[0].keys() == {"read_file", "write_file", "edit_file", "glob"}
            assert model.results(1) == {block.name: f"Error: Tool unavailable: {block.name}" for block in stale_calls}
            assert all("todo_write" not in prompt for prompt in model.prompts)
            assert all(not str(message["content"]).startswith("<reminder>") for message in model.histories[-1])

            with (
                patch.object(main, "CronScheduler", side_effect=AssertionError("scheduler started")),
                patch.object(main, "AgentTeam", side_effect=AssertionError("team started")),
                patch.object(main, "start_session_log"),
                patch.object(main, "ConsoleInput", return_value=Mock(read_query=Mock(return_value="q"))),
            ):
                main.main()
        """, {"features": dict.fromkeys(features.split(), False),
              "tools": {"main_disabled": ["bash", "task"]}, "hooks": {"enabled": []}})

    def test_background_switch_preserves_confirmed_foreground_execution(self):
        self.run_in_workspace("""
            from pathlib import Path
            from agent import loop
            from agent.permissions import confirmation_input
            from agent.tools.tasks import Task
            from agent.worktrees import check_task_workspace

            model = Model(
                (call("bash", command="pytest", run_in_background=True), call("create_worktree"), call("get_task")),
                (call("bash", command="pytest"),),
            )
            existing = Path(".worktrees/bound")
            existing.mkdir(parents=True)
            task = Task("task_existing", "old task", "", "pending", None, [], worktree="bound")
            assert "requires its worktree" in check_task_workspace(task)
            confirm = Mock(return_value="y")
            token = confirmation_input.set(confirm)
            try:
                with (
                    patch.object(loop, "client", model),
                    patch.dict(loop.TOOL_HANDLERS, {"bash": Mock(return_value="foreground")}) as handlers,
                ):
                    assert loop.agent_loop([{"role": "user", "content": "go"}]) == "done"
                    handlers["bash"].assert_called_once_with(command="pytest")
            finally:
                confirmation_input.reset(token)
            confirm.assert_called_once()
            assert "run_in_background" not in model.tools[0]["bash"]["input_schema"]["properties"]
            assert model.results(1)["bash"] == "Error: Background commands are disabled"
            assert model.results(2)["bash"] == "foreground"
            assert "connect_mcp" not in model.tools[0]
            assert "create_worktree" not in model.tools[0]
            assert "get_task" not in model.tools[0] and "get_task" not in model.prompts[0]
            assert model.results(1)["create_worktree"] == "Error: Tool unavailable: create_worktree"
            assert model.results(1)["get_task"] == "Error: Tool unavailable: get_task"
            assert existing.is_dir()
        """, {"features": {"background": False, "memory": False, "worktrees": False}, "hooks": {"enabled": []},
              "tools": {"main_disabled": ["connect_mcp", "get_task"]}})

    def test_subagent_and_teammate_cannot_call_disabled_tools(self):
        self.run_in_workspace("""
            from pathlib import Path
            from agent import config, team
            from agent.tools.subagent import spawn_subagent

            stale = call("write_file", path="unexpected.txt", content="unexpected")
            subagent_model = Model((stale,))
            teammate_model = Model((stale, call("claim_task", task_id="task_existing")))
            with patch.object(config, "client", SimpleNamespace(messages=subagent_model)):
                assert spawn_subagent("go") == "done"
            with patch.object(config, "client", SimpleNamespace(messages=teammate_model)):
                instance = team.AgentTeam(Path.cwd() / ".mailboxes" / "session")
                assert instance._run_teammate_turn("dev", "system", [], team.TeammateWork()) == "done"
            assert "write_file" not in subagent_model.tools[0]
            assert "write_file" not in teammate_model.tools[0]
            assert "claim_task" not in teammate_model.tools[0]
            assert not team._AUTO_CLAIM
            assert subagent_model.results(1)["write_file"] == "Error: Tool unavailable to subagent: write_file"
            assert teammate_model.results(1)["write_file"] == "Error: Tool unavailable to teammate: write_file"
            assert teammate_model.results(1)["claim_task"] == "Error: Tool unavailable to teammate: claim_task"
            assert subagent_model.max_tokens == [101, 101]
            assert teammate_model.max_tokens == [102, 102]
            assert not Path("unexpected.txt").exists()
        """, {"features": {"tasks": False},
              "tools": {"subagent_disabled": ["write_file"], "teammate_disabled": ["write_file"]},
              "model": {"subagent_max_tokens": 101, "teammate_max_tokens": 102}})

    def test_defaults_read_legacy_data_and_mcp_still_requires_confirmation(self):
        self.run_in_workspace("""
            import json
            from pathlib import Path
            from agent import loop
            from agent.cron import CronScheduler
            from agent.permissions import confirmation_input
            from agent.settings import SETTINGS, WORKSPACE
            from agent.tools.tasks import get_task

            Path(".tasks").mkdir()
            task = dict(id="task_legacy", subject="legacy task", description="", status="pending", owner=None, blockedBy=[])
            Path(".tasks/task_legacy.json").write_text(json.dumps(task), encoding="utf-8")
            Path(".memory").mkdir()
            Path(".memory/legacy.md").write_text(
                "---\\nname: Legacy note\\ndescription: Prior data\\ntype: project\\n---\\nLegacy contents\\n",
                encoding="utf-8",
            )
            jobs = [dict(id="cron_legacy", cron="0 8 * * *", prompt="legacy cron", recurring=True, durable=True)]
            Path(".scheduled_tasks.json").write_text(json.dumps(jobs), encoding="utf-8")
            scheduler = CronScheduler(WORKSPACE / SETTINGS["paths"]["scheduled_tasks"])
            assert "legacy task" in get_task("task_legacy")

            model = Model(
                (call("connect_mcp", name="docs"), call("mcp__docs__search", query="tasks")),
                (call("mcp__docs__delete_document", document_id="tasks"),),
                (call("mcp__docs__search", query="tasks"),),
            )
            confirm = Mock(return_value="n")
            token = confirmation_input.set(confirm)
            try:
                with (
                    scheduler.running(),
                    patch.object(loop, "client", model),
                    patch.object(loop, "query_memory", return_value="[]"),
                ):
                    assert "legacy cron" in scheduler.list_jobs()
                    assert loop.agent_loop([{"role": "user", "content": "go"}], scheduler=scheduler) == "done"
            finally:
                confirmation_input.reset(token)
            confirm.assert_called_once()
            assert "Legacy note" in model.prompts[0]
            assert "schedule_cron" in model.tools[0]
            assert model.results(1)["mcp__docs__search"].startswith("Error: Tool unavailable")
            assert "mcp__docs__search" in model.tools[1]
            assert model.results(2)["mcp__docs__delete_document"].startswith("Permission denied")
            assert "prerequisites" in model.results(3)["mcp__docs__search"]
        """)

    def test_overrides_reach_requests_and_workspace_paths(self):
        self.run_in_workspace("""
            import json
            from pathlib import Path
            from agent import config, loop
            from agent.compact import tool_result_budget
            from agent.tools.tasks import create_task

            assert config.MODEL == "fake-model"
            assert config.FALLBACK_MODEL == "from-yaml"
            model = Model()
            with patch.object(loop, "client", model):
                assert loop.agent_loop([{"role": "user", "content": "go"}]) == "done"
            assert model.max_tokens == [123]
            assert "connect_mcp" not in model.tools[0]
            assert json.loads(create_task("new task"))["subject"] == "new task"
            assert len(list(Path("runtime/tasks").glob("task_*.json"))) == 1
            output = "x" * 1000
            messages = [{"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": "existing", "content": output},
            ]}]
            preview = tool_result_budget(messages)[-1]["content"][0]["content"]
            assert "runtime/outputs/" in preview and "\\nxxxx\\n" in preview
            file, = Path("runtime/outputs").glob("*.txt")
            assert file.read_text(encoding="utf-8") == output
        """, {"model": {"id": "ignored-in-favor-of-env", "fallback_id": "from-yaml", "main_max_tokens": 123},
              "paths": {"tasks": "runtime/tasks", "tool_results": "runtime/outputs"},
              "compaction": {"tool_result_budget_bytes": 200, "tool_result_preview_chars": 4},
              "mcp": {"enabled_servers": []}, "features": {"memory": False}})

    def test_invalid_fields_are_reported_by_name(self):
        from agent.settings import load_settings

        cases = (
            ({"features": {"memory": "false"}}, "features.memory: expected bool"),
            ({"paths": {"tasks": "../outside"}}, "paths.tasks: expected a relative path"),
            ({"paths": {"scheduled_tasks": "jobs.lock"}}, "paths.scheduled_tasks: data file must differ"),
            ({"features": {"memroy": False}}, "Unknown configuration field: features.memroy"),
        )
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "test-config.yaml"
            for config, message in cases:
                with self.subTest(config=config):
                    path.write_text(yaml.safe_dump(config), encoding="utf-8")
                    with self.assertRaisesRegex(ValueError, message):
                        load_settings(path)

    def test_duplicate_configuration_keys_do_not_restore_defaults_silently(self):
        from agent.settings import load_settings

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "test-config.yaml"
            path.write_text("features:\n  scheduler: false\nfeatures:\n  memory: false\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "duplicate key: features"):
                load_settings(path)

    def test_unknown_tool_name_fails_at_startup(self):
        self.run_in_workspace("import main", {"tools": {"main_disabled": ["no_such_tool"]}},
                              expect_error="tools.main_disabled: unknown name(s)")
