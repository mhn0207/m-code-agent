# s15 队友各有一段对话和一个文件收件箱。Lead 只收到它们主动发送的消息和最终汇报。
import json
import logging
import re
from concurrent.futures import Future
from dataclasses import asdict, dataclass
from pathlib import Path
from queue import Empty, SimpleQueue
from threading import Event, Lock, Thread
from time import monotonic, time

from .compact import micro_compact, snip_compact
from .hooks import trigger_hooks
from .settings import FEATURES, SETTINGS, select_tools
from .team_protocols import (
    REQUEST_PLAN_TOOL, REQUEST_SHUTDOWN_TOOL, REQUEST_TYPES, RESPONSE_TYPES, REVIEW_PLAN_TOOL, SUBMIT_PLAN_TOOL,
    TeamProtocols,
)
from .tools import BASE_HANDLERS, BASE_TOOLS
from .tools.bash import run_teammate_bash
from .tools.files import use_tool_workspace
from .tools.tasks import TASK_ID_SCHEMA, TASK_TOOLS, Task, claim_next_task, claim_task_for_owner, complete_task, list_tasks
from .worktrees import check_task_workspace, worktree_path


logger = logging.getLogger(__name__)
LEAD = "lead"
MAX_TEAMMATE_ROUNDS = SETTINGS["team"]["max_rounds"]
IDLE_POLL_INTERVAL = SETTINGS["team"]["idle_poll_seconds"]
IDLE_TIMEOUT = SETTINGS["team"]["idle_timeout_seconds"]
AGENT_NAME = r"[a-z][a-z0-9_-]{0,31}"
WINDOWS_DEVICE = r"(?:con|prn|aux|nul|com[1-9]|lpt[1-9])"


def _valid_name(name: str) -> bool:
    return (
        isinstance(name, str) and re.fullmatch(AGENT_NAME, name) is not None
        and re.fullmatch(WINDOWS_DEVICE, name) is None
    )


class MessageBus:
    def __init__(self, directory: Path):
        self.directory = directory.absolute()
        self._lock = Lock()

    def _inbox_path(self, agent: str) -> Path:
        if not _valid_name(agent):
            raise ValueError(f"Invalid agent name: {agent}")
        path = self.directory / f"{agent}.jsonl"
        if path.resolve() != path:
            raise ValueError(f"Unexpected mailbox path: {agent}")
        return path

    def send(
        self, from_agent: str, to_agent: str, content: str, msg_type: str = "message", *, metadata: dict | None = None,
    ) -> None:
        message = {"from": from_agent, "to": to_agent, "content": content, "type": msg_type, "ts": time()}
        if metadata is not None:
            message["metadata"] = metadata
        with self._lock:
            inbox = self._inbox_path(to_agent)
            inbox.parent.mkdir(parents=True, exist_ok=True)
            with inbox.open("a", encoding="utf-8", newline="\n") as output:
                output.write(json.dumps(message, ensure_ascii=False) + "\n")

    def read_inbox(self, agent: str) -> list[dict]:
        # 追加与「读完删除」共用一把锁，避免线程刚写好的消息被另一线程删掉。
        with self._lock:
            inbox = self._inbox_path(agent)
            try:
                lines = inbox.read_text(encoding="utf-8").split("\n")
            except FileNotFoundError:
                return []
            messages = []
            for line in lines:
                if not line:
                    continue
                try:
                    message = json.loads(line)
                    if (
                        not isinstance(message, dict) or message.get("to") != agent
                        or not _valid_name(message.get("from")) or not isinstance(message.get("content"), str)
                        or not isinstance(message.get("type", "message"), str)
                    ):
                        raise ValueError("Invalid inbox message")
                except ValueError:
                    logger.warning("[团队] %s 的收件箱有一条无效记录", agent)
                    continue
                messages.append(message)
            inbox.unlink()
            return messages


SPAWN_TOOL = {
    "name": "spawn_teammate",
    "description": "Start a parallel teammate with a focused assignment. It reports through the team inbox.",
    "input_schema": {
        "type": "object",
        "properties": {
            "name": {"type": "string", "pattern": f"^{AGENT_NAME}$"},
            "role": {"type": "string", "minLength": 1},
            "prompt": {"type": "string", "minLength": 1},
        },
        "required": ["name", "role", "prompt"],
    },
}
SEND_TOOL = {
    "name": "send_message",
    "description": "Send a message to lead or an active teammate by name. Delivery is asynchronous.",
    "input_schema": {
        "type": "object",
        "properties": {"to": {"type": "string"}, "content": {"type": "string", "minLength": 1}},
        "required": ["to", "content"],
    },
}
INBOX_TOOL = {
    "name": "check_inbox",
    "description": "Read and consume new teammate messages. Inbox updates may also arrive in conversation history.",
    "input_schema": {"type": "object", "properties": {}},
}
TEAM_TOOLS = [SPAWN_TOOL, SEND_TOOL, INBOX_TOOL, REQUEST_SHUTDOWN_TOOL, REQUEST_PLAN_TOOL, REVIEW_PLAN_TOOL]
TEAMMATE_TOOLS = [tool for tool in BASE_TOOLS if tool["name"] in {"bash", "read_file", "write_file"}]
TEAMMATE_TOOLS += [SEND_TOOL, SUBMIT_PLAN_TOOL]
TEAMMATE_TOOLS += [tool for tool in TASK_TOOLS if tool["name"] in {"list_tasks", "complete_task"}]
TEAMMATE_TOOLS.append({
    "name": "claim_task",
    "description": "Claim a ready task as yourself." + (
        " Use complete_task when the work is done." if "complete_task" not in SETTINGS["tools"]["teammate_disabled"] else ""
    ),
    "input_schema": {"type": "object", "properties": {"task_id": TASK_ID_SCHEMA}, "required": ["task_id"]},
})
_TASK_TOOL_NAMES = {"list_tasks", "claim_task", "complete_task"}
TEAMMATE_TOOLS = [
    tool for tool in select_tools(TEAMMATE_TOOLS, "teammate")
    if FEATURES["tasks"] or tool["name"] not in _TASK_TOOL_NAMES
]
_TEAMMATE_TOOL_NAMES = frozenset(tool["name"] for tool in TEAMMATE_TOOLS)
_AUTO_CLAIM = {"claim_task", "complete_task"} <= _TEAMMATE_TOOL_NAMES


@dataclass
class TeammateWork:
    # 每个队友线程有自己的当前任务。只有认领成功后才切换目录，完成后恢复默认目录。
    task: Task | None = None

    @property
    def workspace(self) -> Path | None:
        if self.task is not None and self.task.worktree:
            return worktree_path(self.task.worktree)
        return None


class AgentTeam:
    def __init__(self, mailbox_dir: Path):
        self.bus = MessageBus(mailbox_dir)
        self.protocols = TeamProtocols(self.bus.send)
        # 结束的名字仍登记在本次会话，防止同名新队友收到上一次分工的消息。
        self._teammates: dict[str, bool] = {}
        self._lock = Lock()
        self._closed = Event()
        self._lead_requests = SimpleQueue()

    def spawn_teammate_thread(self, name: str, role: str, prompt: str) -> str:
        if not _valid_name(name) or name == LEAD:
            return "Error: Invalid or reserved teammate name"
        if not all(isinstance(value, str) and value.strip() for value in (role, prompt)):
            return "Error: role and prompt must be non-empty strings"
        with self._lock:
            if self._closed.is_set():
                return "Error: Team is closed"
            if name in self._teammates:
                return f"Error: Teammate name is already in use: {name}"
            thread = Thread(target=self._run_teammate, args=(name, role, prompt), name=f"teammate-{name}", daemon=True)
            self._teammates[name] = True
            try:
                thread.start()
            except RuntimeError as exc:
                del self._teammates[name]
                return f"Error: Could not start teammate {name}: {exc}"
        return f"Started teammate {name} ({role}). Results will arrive in the inbox."

    def send_message(self, to: str, content: str) -> str:
        return self._send_message(LEAD, to, content)

    def _send_message(self, sender: str, to: str, content: str) -> str:
        if not _valid_name(to) or not isinstance(content, str) or not content.strip():
            return "Error: send_message requires a valid recipient and non-empty content"
        with self._lock:
            if self._closed.is_set():
                return "Error: Team is closed"
            if to != LEAD and not self._teammates.get(to):
                return f"Error: No active teammate named {to}"
            try:
                self.bus.send(sender, to, content)
            except (OSError, ValueError, RuntimeError) as exc:
                return f"Error: Could not send message: {exc}"
        return f"Sent message to {to}"

    def request_shutdown(self, name: str, reason: str = "No further work is needed.") -> str:
        if not _valid_name(name) or not isinstance(reason, str):
            return "Error: request_shutdown requires a valid teammate name and text reason"
        with self._lock:
            if self._closed.is_set() or not self._teammates.get(name):
                return f"Error: No active teammate named {name}"
            # 模型重复发起关机时复用还在等待的请求，队友只需回复一次。
            for state in self.protocols.requests.values():
                if state.type == "shutdown" and state.target == name and state.status == "pending":
                    return json.dumps(asdict(state), ensure_ascii=False)
            try:
                state = self.protocols.request("shutdown", LEAD, name, reason)
            except (OSError, ValueError, RuntimeError) as exc:
                return f"Error: Could not request shutdown: {exc}"
            return json.dumps(asdict(state), ensure_ascii=False)

    def request_plan(self, name: str, prompt: str = "") -> str:
        if not _valid_name(name) or name == LEAD or not isinstance(prompt, str):
            return "Error: request_plan requires a valid teammate name and text prompt"
        # 这是 Lead 的分工消息。收到 submit_plan 后才有一条需要审批的协议请求。
        instruction = "Prepare a plan and call submit_plan. Wait for Lead's decision before acting on the plan."
        return self.send_message(name, f"{instruction}\n{prompt}".rstrip())

    def _submit_plan(self, name: str, plan: str) -> str:
        if not isinstance(plan, str) or not plan.strip():
            return "Error: plan must be a non-empty string"
        with self._lock:
            if self._closed.is_set() or not self._teammates.get(name):
                return f"Error: No active teammate named {name}"
            try:
                state = self.protocols.request("plan_approval", name, LEAD, plan)
            except (OSError, ValueError, RuntimeError) as exc:
                return f"Error: Could not submit plan: {exc}"
            return json.dumps(asdict(state), ensure_ascii=False)

    def review_plan(self, request_id: str, approve: bool, feedback: str = "") -> str:
        if not isinstance(request_id, str) or type(approve) is not bool or not isinstance(feedback, str):
            return "Error: review_plan requires a request ID, boolean approve, and text feedback"
        with self._lock:
            state = self.protocols.requests.get(request_id)
            if state is None or state.type != "plan_approval":
                return f"Error: Plan approval request not found: {request_id}"
            if self._closed.is_set() or not self._teammates.get(state.sender):
                return f"Error: No active teammate named {state.sender}"
            decision = "approved" if approve else "rejected"
            try:
                self.protocols.reply(state, approve, feedback or f"Plan {decision}.")
            except (OSError, ValueError, RuntimeError) as exc:
                return f"Error: Could not review plan: {exc}"
            return f"Plan {decision}: {request_id}. Decision sent to {state.sender}."

    def _consume_inbox(self, name: str) -> tuple[bool, list[dict]]:
        # 所有入口先过协议分发，再把读到的普通消息和有效协议消息交给模型。
        with self._lock:
            visible = []
            for message in self.bus.read_inbox(name):
                kind = message.get("type")
                if kind in REQUEST_TYPES:
                    state = self.protocols.match_request(message)
                    if state is None:
                        continue
                    if kind == "shutdown_request":
                        self.protocols.reply(state, True, f"{name} finished its current work and stopped.")
                        self._teammates[name] = False
                        return True, visible
                elif kind in RESPONSE_TYPES:
                    state = self.protocols.match_response(message)
                    if state is None:
                        continue
                    message["metadata"]["status"] = state.status
                visible.append(message)
            return False, visible

    def consume_lead_inbox(self) -> list[dict]:
        return self._consume_inbox(LEAD)[1]

    def check_inbox(self) -> str:
        try:
            return json.dumps(self.consume_lead_inbox(), ensure_ascii=False)
        except (OSError, ValueError, RuntimeError) as exc:
            return f"Error: Could not read inbox: {exc}"

    def inbox_notification(self) -> dict[str, str] | None:
        try:
            messages = self.consume_lead_inbox()
        except (OSError, ValueError, RuntimeError):
            logger.exception("[团队] 无法读取 Lead 的收件箱")
            return None
        if messages:
            return {"type": "text", "text": f"[Inbox]\n{json.dumps(messages, ensure_ascii=False)}"}
        return None

    def service_next_tool_request(self) -> bool:
        try:
            name, block, workspace, result = self._lead_requests.get_nowait()
        except Empty:
            return False
        try:
            logger.info("[团队] %s 请求 %s", name, block.name)
            print(f"\n[队友 {name}] 请求调用 {block.name}。", flush=True)
            with use_tool_workspace(workspace):
                denial = trigger_hooks("PreToolUse", block)
                if denial is not None:
                    output = f"Permission denied: {denial}"
                elif block.name == "bash":
                    # 审批在 Lead 终端完成，命令获准后再由队友线程运行。
                    output = None
                else:
                    # Lead 在同一目录下检查权限并写入，防止队友插队覆盖首次创建的文件。
                    output = BASE_HANDLERS[block.name](**block.input)
                    trigger_hooks("PostToolUse", block, output)
        except Exception as exc:
            logger.exception("[团队] %s 的 %s 调用失败", name, block.name)
            output = f"Error: Teammate tool request failed ({type(exc).__name__})."
        result.set_result(output)
        return True

    def _run_tool(self, name: str, block, work: TeammateWork) -> str:
        if block.name not in _TEAMMATE_TOOL_NAMES:
            return f"Error: Tool unavailable to teammate: {block.name}"
        workspace = work.workspace
        if block.name in {"bash", "write_file"}:
            # 队友把需要终端协调的请求交给 Lead，等待自己的回执。其它队友仍可继续。
            result = Future()
            with self._lock:
                if self._closed.is_set():
                    return "Error: Team is closed"
                self._lead_requests.put((name, block, workspace, result))
            output = result.result()
            if output is not None:
                return output
            if self._closed.is_set():
                return "Error: Team is closed"
            output = run_teammate_bash(**block.input, cwd=workspace)
        elif block.name in {"read_file", "send_message", "submit_plan", "list_tasks", "claim_task", "complete_task"}:
            denial = trigger_hooks("PreToolUse", block)
            if denial is not None:
                return f"Permission denied: {denial}"
            if block.name == "read_file":
                with use_tool_workspace(workspace):
                    output = BASE_HANDLERS[block.name](**block.input)
            elif block.name == "send_message":
                # 发件人由框架提供，模型只能指定收件人和内容。
                output = self._send_message(name, block.input["to"], block.input["content"])
            elif block.name == "submit_plan":
                output = self._submit_plan(name, block.input["plan"])
            elif block.name == "list_tasks":
                output = list_tasks(**block.input)
            elif block.name == "claim_task":
                if work.task is not None:
                    return f"Error: Complete current task {work.task.id} before claiming another"
                output, work.task = claim_task_for_owner(block.input["task_id"], name, check_task_workspace)
            else:
                task_id = block.input["task_id"]
                output = complete_task(task_id, owner=name)
                if output.startswith("Completed ") and work.task is not None and work.task.id == task_id:
                    work.task = None
        else:
            return f"Error: Tool unavailable to teammate: {block.name}"
        trigger_hooks("PostToolUse", block, output)
        return output

    def close(self) -> None:
        # CLI 退出时唤醒空闲线程，并释放尚未获得终端答复的队友。
        with self._lock:
            self._closed.set()
            while True:
                try:
                    _, _, _, result = self._lead_requests.get_nowait()
                except Empty:
                    return
                result.set_result("Error: Team is closed")

    def _run_teammate(self, name: str, role: str, prompt: str) -> None:
        try:
            self._teammate_loop(name, role, prompt)
        except Exception as exc:
            logger.exception("[团队] 队友 %s 运行失败", name)
            self._report_result(name, f"Error: Teammate {name} failed ({type(exc).__name__}).")
        finally:
            with self._lock:
                self._teammates[name] = False
                for state in self.protocols.requests.values():
                    if state.status != "pending" or name not in (state.sender, state.target):
                        continue
                    if state.type == "plan_approval":
                        # 关机可能排在计划回复前面。队友已退出，未交付的计划决定随之关闭。
                        state.status = "rejected"
                        continue
                    if state.response is not None:
                        continue  # 已寄出的关机回执仍由 Lead 完成匹配。
                    if state.type == "shutdown" and not self._closed.is_set():
                        try:
                            self.protocols.reply(state, False, f"{name} stopped without confirming shutdown.")
                            continue
                        except (OSError, ValueError, RuntimeError):
                            logger.exception("[团队] 无法发送 %s 的关机结果", name)
                    state.status = "rejected"

    def _report_result(self, name: str, summary: str) -> None:
        with self._lock:
            if self._closed.is_set():
                return
            try:
                self.bus.send(name, LEAD, summary, "result")
            except (OSError, ValueError, RuntimeError):
                logger.exception("[团队] 无法发送 %s 的汇报", name)

    @staticmethod
    def _append_inbox(messages: list, inbox: list[dict]) -> None:
        if inbox:
            messages.append({"role": "user", "content": f"[Inbox]\n{json.dumps(inbox, ensure_ascii=False)}"})

    def _teammate_loop(self, name: str, role: str, prompt: str) -> None:
        from .config import SUB_SYSTEM

        instructions = [
            f"{SUB_SYSTEM}\nYou are teammate {name}. Your assigned role is {role}.",
            "Read team inbox messages for coordination.",
        ]
        if "claim_task" in _TEAMMATE_TOOL_NAMES:
            instructions.append("The lead can assign work and ready board tasks can be claimed.")
        if "complete_task" in _TEAMMATE_TOOL_NAMES:
            instructions.append("Call complete_task only after finishing all file operations for your current task.")
        if "send_message" in _TEAMMATE_TOOL_NAMES:
            instructions.append("Use send_message to communicate with the lead and teammates.")
        if "submit_plan" in _TEAMMATE_TOOL_NAMES:
            instructions.append("When asked for a plan, use submit_plan and wait for the lead's decision before acting on it.")
        system = " ".join(instructions)
        messages = [{"role": "user", "content": prompt}]
        work = TeammateWork()
        while not self._closed.is_set():
            summary = self._run_teammate_turn(name, system, messages, work)
            if summary is None:
                return
            self._report_result(name, summary)
            if not self._idle_poll(name, messages, work):
                return

    def _idle_poll(self, name: str, messages: list, work: TeammateWork) -> bool:
        deadline = monotonic() + IDLE_TIMEOUT
        while not self._closed.wait(min(IDLE_POLL_INTERVAL, max(0, deadline - monotonic()))):
            # 消息优先于任务板。关机在这里直接回执，不启动下一轮模型请求。
            stopped, inbox = self._consume_inbox(name)
            if stopped:
                return False
            if inbox:
                self._append_inbox(messages, inbox)
                return True
            with self._lock:
                awaiting_review = any(
                    state.type == "plan_approval" and state.sender == name and state.status == "pending"
                    for state in self.protocols.requests.values()
                )
            task = None
            if _AUTO_CLAIM and not awaiting_review and work.task is None and not self._closed.is_set():
                try:
                    task = claim_next_task(name, check_task_workspace)
                except (OSError, TypeError, ValueError):
                    logger.exception("[团队] %s 读取待认领任务失败", name)
            if task is not None:
                work.task = task
                messages.append({
                    "role": "user",
                    "content": f"[Claimed task {task.id}] {task.subject}\n{task.description}",
                })
                return True
            if monotonic() >= deadline:
                self._report_result(name, f"{name} stopped after {IDLE_TIMEOUT}s without new work.")
                return False
        return False

    def _run_teammate_turn(self, name: str, system: str, messages: list, work: TeammateWork) -> str | None:
        from .config import MODEL, client

        for _ in range(MAX_TEAMMATE_ROUNDS):
            stopped, inbox = self._consume_inbox(name)
            if stopped or self._closed.is_set():
                return None
            self._append_inbox(messages, inbox)
            # s08 只裁剪消息列表。每次请求都重新带同一份身份和角色，不依赖历史里是否还有原话。
            if FEATURES["compaction"]:
                messages[:] = micro_compact(snip_compact(messages))
            workspace = work.workspace
            current_system = f"{system}\nCurrent task worktree: {workspace}" if workspace else system
            response = client.messages.create(
                model=MODEL, system=current_system, messages=messages, tools=TEAMMATE_TOOLS,
                max_tokens=SETTINGS["model"]["teammate_max_tokens"],
            )
            if response.stop_reason == "max_tokens":
                return "Error: Teammate response was truncated before it could finish."
            tool_calls = [block for block in response.content if block.type == "tool_use"]
            if not tool_calls:
                summary = "\n".join(block.text for block in response.content if block.type == "text")
                if not summary:
                    return "Error: Teammate returned no final summary."
                messages.append({"role": "assistant", "content": response.content})
                return summary

            messages.append({"role": "assistant", "content": response.content})
            results = []
            new_mail = []
            for block in tool_calls:
                # 当前调用结束后再看邮箱，关机可阻止同一批里尚未开始的工具。
                stopped, inbox = self._consume_inbox(name)
                if stopped or self._closed.is_set():
                    return None
                new_mail.extend(inbox)
                try:
                    output = self._run_tool(name, block, work)
                except (KeyError, OSError, TypeError, ValueError) as exc:
                    output = f"Error: {exc}"
                results.append({"type": "tool_result", "tool_use_id": block.id, "content": output})
            messages.append({"role": "user", "content": results})
            # 先交回整批工具结果，再补入收件箱消息，避免把工具请求和结果拆开。
            self._append_inbox(messages, new_mail)
        return f"Error: Teammate {name} reached the {MAX_TEAMMATE_ROUNDS}-round limit."
