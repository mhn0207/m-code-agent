# s13 的后台命令状态属于一次 CLI 会话。工作线程只运行命令，再把完成结果交回主线程。
import logging
import re
from itertools import count
from queue import Empty, SimpleQueue
from threading import Thread
from xml.sax.saxutils import escape

from .hooks import trigger_hooks
from .settings import SETTINGS
from .tools.bash import BashResult, run_background_bash


logger = logging.getLogger(__name__)
_keywords = "|".join(re.escape(word) for word in SETTINGS["shell"]["background_keywords"])
SLOW_COMMAND_WORDS = re.compile(rf"\b(?:{_keywords})\b", re.IGNORECASE) if _keywords else None
PREVIEW_CHARS = SETTINGS["shell"]["background_preview_chars"]


def should_run_background(tool_name: str, tool_input: dict) -> bool:
    if tool_name != "bash":
        return False
    # 显式给 false 时也要尊重它。只有没传这个参数，才用关键词猜命令可能比较慢。
    if "run_in_background" in tool_input:
        return tool_input["run_in_background"] is True
    return SLOW_COMMAND_WORDS is not None and SLOW_COMMAND_WORDS.search(tool_input["command"]) is not None


class BackgroundTasks:
    def __init__(self):
        self._ids = count(1)
        # SimpleQueue 可以安全地让多个工作线程提交结果，主线程逐条取出，每条只取一次。
        self._finished = SimpleQueue()

    def start_background_task(self, block) -> str:
        bg_id = f"bg_{next(self._ids):04d}"
        command = block.input["command"]

        def worker():
            try:
                result = run_background_bash(command)
            except Exception as exc:
                # 即使执行函数意外抛错，也给模型一条结束通知，避免它一直认为命令在跑。
                logger.exception("[后台任务] %s 执行出错", bg_id)
                result = BashResult("failed", f"Error: Background command failed ({type(exc).__name__}).")
            self._finished.put((bg_id, block, result))

        try:
            # 权限检查已在主线程完成。daemon=True 让 CLI 退出时无需等待这个线程。
            Thread(target=worker, name=bg_id, daemon=True).start()
        except RuntimeError:
            logger.exception("[后台任务] %s 无法启动", bg_id)
            return f"Error: Could not start background task {bg_id}."
        return f"[Background task {bg_id} started] Result will be available when complete."

    def collect_background_results(self) -> list[dict[str, str]]:
        notifications = []
        while True:
            try:
                bg_id, block, result = self._finished.get_nowait()
            except Empty:
                return notifications
            # 拿到真实输出后才触发 PostToolUse。回调仍由主线程执行。
            trigger_hooks("PostToolUse", block, result.render())
            preview = result.render(PREVIEW_CHARS)
            logger.info("[后台任务] %s 结束，输出预览 %s", bg_id, preview)
            notifications.append({
                "type": "text",
                "text": (
                    "<task_notification>\n"
                    f"  <task_id>{bg_id}</task_id>\n"
                    f"  <status>{result.status}</status>\n"
                    f"  <command>{escape(block.input['command'])}</command>\n"
                    f"  <summary>{escape(preview)}</summary>\n"
                    "</task_notification>"
                ),
            })
