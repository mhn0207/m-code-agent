# 普通输入可以在后台等，主线程在这段时间内仍能交付定时任务。
from collections import deque
from queue import Empty, SimpleQueue
from threading import Thread


PROMPT = "\033[36mm >> \033[0m"
EXIT_WORDS = ("q", "exit", "")


class ConsoleInput:
    def __init__(self):
        self._pending: SimpleQueue[str | None] | None = None
        self._saved: deque[str | None] = deque()

    def read_query(self, *, timeout: float) -> str | None:
        if self._saved:
            return self._saved.popleft()
        if self._pending is None:
            self._pending = SimpleQueue()
            Thread(target=self._read_input, args=(self._pending,), daemon=True).start()
        return self._take_query(timeout)

    @staticmethod
    def _read_input(result: SimpleQueue[str | None]) -> None:
        try:
            query = input(PROMPT)
        except (EOFError, KeyboardInterrupt):
            query = None
        result.put(query)

    def _take_query(self, timeout: float | None) -> str | None:
        # 超时时保留现有输入请求。再次等待时不会开第二条线程抢 stdin。
        assert self._pending is not None
        query = self._pending.get(timeout=timeout)
        self._pending = None
        return query

    def confirm(self, prompt: str) -> str:
        if self._pending is not None:
            try:
                query = self._take_query(0)
            except Empty:
                # 定时回合或队友需要审批时，先结束等待中的普通输入，再显示确认提示。
                # 即使用户此前键入了 y，那一行也不能批准这次工具调用。
                print("请先按 Enter 结束当前输入，再确认工具调用。", flush=True)
                query = self._take_query(None)
                if query is not None and not query.strip():
                    return input(prompt)
            self._saved.append(query)

        if self._saved and (self._saved[0] is None or self._saved[0].strip().lower() in EXIT_WORDS):
            raise EOFError
        return input(prompt)
