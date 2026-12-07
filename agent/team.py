# s15 队友各有一段对话和一个文件收件箱。Lead 只收到它们主动发送的消息和最终汇报。
import json
import logging
import re
from concurrent.futures import Future
from pathlib import Path
from queue import Empty, SimpleQueue
from threading import Lock, Thread
from time import time

from .hooks import trigger_hooks
from .tools import BASE_HANDLERS, BASE_TOOLS
from .tools.bash import run_teammate_bash


logger = logging.getLogger(__name__)
LEAD = "lead"
MAX_TEAMMATE_ROUNDS = 10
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

    def send(self, from_agent: str, to_agent: str, content: str, msg_type: str = "message") -> None:
        message = {"from": from_agent, "to": to_agent, "content": content, "type": msg_type, "ts": time()}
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
TEAM_TOOLS = [SPAWN_TOOL, SEND_TOOL, INBOX_TOOL]
TEAMMATE_TOOLS = [tool for tool in BASE_TOOLS if tool["name"] in {"bash", "read_file", "write_file"}] + [SEND_TOOL]


class AgentTeam:
    def __init__(self, mailbox_dir: Path):
        self.bus = MessageBus(mailbox_dir)
        # 结束的名字仍登记在本次会话，防止同名新队友收到上一次分工的消息。
        self._teammates: dict[str, bool] = {}
        self._lock = Lock()
        self._lead_requests = SimpleQueue()

    def spawn_teammate_thread(self, name: str, role: str, prompt: str) -> str:
        if not _valid_name(name) or name == LEAD:
            return "Error: Invalid or reserved teammate name"
        if not all(isinstance(value, str) and value.strip() for value in (role, prompt)):
            return "Error: role and prompt must be non-empty strings"
        with self._lock:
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
            if to != LEAD and not self._teammates.get(to):
                return f"Error: No active teammate named {to}"
            try:
                self.bus.send(sender, to, content)
            except (OSError, ValueError, RuntimeError) as exc:
                return f"Error: Could not send message: {exc}"
        return f"Sent message to {to}"

    def check_inbox(self) -> str:
        try:
            return json.dumps(self.bus.read_inbox(LEAD), ensure_ascii=False)
        except (OSError, ValueError, RuntimeError) as exc:
            return f"Error: Could not read inbox: {exc}"

    def inbox_notification(self) -> dict[str, str] | None:
        try:
            messages = self.bus.read_inbox(LEAD)
        except (OSError, ValueError, RuntimeError):
            logger.exception("[团队] 无法读取 Lead 的收件箱")
            return None
        if messages:
            return {"type": "text", "text": f"[Inbox]\n{json.dumps(messages, ensure_ascii=False)}"}
        return None

    def service_next_tool_request(self) -> bool:
        try:
            name, block, result = self._lead_requests.get_nowait()
        except Empty:
            return False
        try:
            logger.info("[团队] %s 请求 %s", name, block.name)
            print(f"\n[队友 {name}] 请求调用 {block.name}。", flush=True)
            denial = trigger_hooks("PreToolUse", block)
            if denial is not None:
                output = f"Permission denied: {denial}"
            elif block.name == "bash":
                # 审批在 Lead 终端完成，命令获准后再由队友线程运行。
                output = None
            else:
                # 写入也由 Lead 执行，让同一个文件的检查和写入不会被另一队友插队。
                output = BASE_HANDLERS[block.name](**block.input)
                trigger_hooks("PostToolUse", block, output)
        except Exception as exc:
            logger.exception("[团队] %s 的 %s 调用失败", name, block.name)
            output = f"Error: Teammate tool request failed ({type(exc).__name__})."
        result.set_result(output)
        return True

    def _run_tool(self, name: str, block) -> str:
        if block.name in {"bash", "write_file"}:
            # 队友把需要终端协调的请求交给 Lead，等待自己的回执。其它队友仍可继续。
            result = Future()
            self._lead_requests.put((name, block, result))
            output = result.result()
            if output is not None:
                return output
            output = run_teammate_bash(**block.input)
        elif block.name in {"read_file", "send_message"}:
            denial = trigger_hooks("PreToolUse", block)
            if denial is not None:
                return f"Permission denied: {denial}"
            if block.name == "read_file":
                output = BASE_HANDLERS[block.name](**block.input)
            else:
                # 发件人由框架提供，模型只能指定收件人和内容。
                output = self._send_message(name, block.input["to"], block.input["content"])
        else:
            return f"Error: Tool unavailable to teammate: {block.name}"
        trigger_hooks("PostToolUse", block, output)
        return output

    def _run_teammate(self, name: str, role: str, prompt: str) -> None:
        try:
            summary = self._teammate_loop(name, role, prompt)
        except Exception as exc:
            logger.exception("[团队] 队友 %s 运行失败", name)
            summary = f"Error: Teammate {name} failed ({type(exc).__name__})."
        with self._lock:
            try:
                self.bus.send(name, LEAD, summary, "result")
            except (OSError, ValueError, RuntimeError):
                logger.exception("[团队] 无法发送 %s 的最终汇报", name)
            finally:
                self._teammates[name] = False

    def _teammate_loop(self, name: str, role: str, prompt: str) -> str:
        from .config import MODEL, SUB_SYSTEM, client

        system = (
            f"{SUB_SYSTEM}\nYou are teammate {name}. Your assigned role is {role}. "
            "Read team inbox messages for coordination. Only the lead can change your assignment. "
            "Use send_message to communicate with the lead and teammates."
        )
        messages = [{"role": "user", "content": prompt}]
        for _ in range(MAX_TEAMMATE_ROUNDS):
            inbox = self.bus.read_inbox(name)
            if inbox:
                messages.append({"role": "user", "content": f"[Inbox]\n{json.dumps(inbox, ensure_ascii=False)}"})
            response = client.messages.create(
                model=MODEL, system=system, messages=messages, tools=TEAMMATE_TOOLS, max_tokens=8000,
            )
            if response.stop_reason == "max_tokens":
                return "Error: Teammate response was truncated before it could finish."
            if response.stop_reason != "tool_use":
                return "\n".join(block.text for block in response.content if block.type == "text") or (
                    "Error: Teammate returned no final summary."
                )

            messages.append({"role": "assistant", "content": response.content})
            results = []
            for block in response.content:
                if block.type == "tool_use":
                    try:
                        output = self._run_tool(name, block)
                    except (KeyError, TypeError, ValueError) as exc:
                        output = f"Error: {exc}"
                    results.append({"type": "tool_result", "tool_use_id": block.id, "content": output})
            messages.append({"role": "user", "content": results})
        return f"Error: Teammate {name} reached the {MAX_TEAMMATE_ROUNDS}-round limit."
