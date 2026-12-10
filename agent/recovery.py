# s11 的请求级恢复。错误仍抛回主循环，由主循环决定压缩、续写或结束本轮。
import logging
import random
import time
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from math import isfinite

from anthropic import APIStatusError

from .compact import is_context_size_error
from .settings import SETTINGS


logger = logging.getLogger(__name__)
DEFAULT_MAX_TOKENS = SETTINGS["model"]["main_max_tokens"]
ESCALATED_MAX_TOKENS = SETTINGS["model"]["escalated_max_tokens"]
MAX_RETRIES = SETTINGS["recovery"]["max_retries"]
BASE_DELAY_MS = SETTINGS["recovery"]["base_delay_ms"]
MAX_DELAY_MS = SETTINGS["recovery"]["max_delay_ms"]
MAX_RECOVERY_RETRIES = SETTINGS["recovery"]["max_continuations"]
OVERLOADS_BEFORE_FALLBACK = SETTINGS["recovery"]["overloads_before_fallback"]
CONTINUATION_PROMPT = (
    "Output token limit hit. Continue directly from where the answer stopped, without repeating text. "
    "If a tool call was cut off, issue the complete call again."
)


@dataclass
class RecoveryState:
    # 每条用户输入新建一个状态。切到备用模型或调高输出额度只在本轮生效。
    current_model: str
    fallback_model: str | None = None
    max_tokens: int = DEFAULT_MAX_TOKENS
    consecutive_529: int = 0
    has_escalated: bool = False
    continuation_count: int = 0
    reactive_attempted: bool = False


def retry_delay(attempt: int, retry_after: str | None = None) -> float:
    # Retry-After 可以给秒数或 HTTP 日期。无效的值才走本地退避公式。
    if retry_after is not None:
        try:
            seconds = float(retry_after)
        except ValueError:
            try:
                seconds = max(0.0, parsedate_to_datetime(retry_after).timestamp() - time.time())
            except (ValueError, OverflowError, OSError):
                seconds = -1
        if isfinite(seconds) and seconds >= 0:
            return seconds
    base = min(BASE_DELAY_MS * 2 ** attempt, MAX_DELAY_MS) / 1_000
    return base + random.uniform(0, base * 0.25)


def api_status(error: APIStatusError) -> int:
    # 流式请求开始时可能已返回 HTTP 200，随后才用 error 事件报告限流或过载。
    if error.status_code == 200 and isinstance(error.body, dict):
        detail = error.body.get("error", error.body)
        if isinstance(detail, dict):
            kind = detail.get("type")
            if kind == "rate_limit_error":
                return 429
            if kind == "overloaded_error":
                return 529
    return error.status_code


def _send(client, request: dict, state: RecoveryState):
    params = {**request, "model": state.current_model, "max_tokens": state.max_tokens}
    if state.has_escalated and state.max_tokens == ESCALATED_MAX_TOKENS:
        # SDK 会拦截默认配置下预估耗时过长的非流式请求。流式收齐后仍返回同一种 Message。
        with client.messages.stream(**params) as stream:
            return stream.get_final_message()
    return client.messages.create(**params)


def with_retry(client, request: dict, state: RecoveryState):
    # 调用方已关闭 SDK 自动重试。预算只计算首次请求以外的次数。
    for attempt in range(MAX_RETRIES + 1):
        try:
            response = _send(client, request, state)
        except APIStatusError as exc:
            status = api_status(exc)
            state.consecutive_529 = state.consecutive_529 + 1 if status == 529 else 0
            headers = exc.response.headers
            if status not in (429, 529) or attempt == MAX_RETRIES or headers.get("x-should-retry") == "false":
                raise
            if (
                state.consecutive_529 >= OVERLOADS_BEFORE_FALLBACK
                and state.fallback_model
                and state.current_model != state.fallback_model
            ):
                state.current_model = state.fallback_model
                logger.warning("[恢复] 连续 529，后续请求改用备用模型 %s", state.current_model)
            delay = retry_delay(attempt, headers.get("retry-after"))
            logger.warning("[恢复] API %s，%.2f 秒后重试（%d/%d）", status, delay, attempt + 1, MAX_RETRIES)
            time.sleep(delay)
        else:
            state.consecutive_529 = 0
            return response


def request_message(client, request: dict, state: RecoveryState):
    response = with_retry(client, request, state)
    if response.stop_reason != "max_tokens" or state.has_escalated or ESCALATED_MAX_TOKENS == DEFAULT_MAX_TOKENS:
        return response

    # 首次截断直接提高额度重发。同一请求的首个片段不会进入历史或重复显示。
    state.has_escalated = True
    state.max_tokens = ESCALATED_MAX_TOKENS
    logger.info("[恢复] 首次输出截断，输出上限提高到 %d", state.max_tokens)
    try:
        return with_retry(client, request, state)
    except APIStatusError as exc:
        # 仅在接口明确拒绝输出上限时恢复普通额度，用原片段续写。
        if exc.status_code not in (400, 422) or is_context_size_error(exc) or "max_tokens" not in str(exc).lower():
            raise
        state.max_tokens = DEFAULT_MAX_TOKENS
        logger.warning("[恢复] 当前模型拒绝 %d 的输出上限，改用 %d 续写", ESCALATED_MAX_TOKENS, DEFAULT_MAX_TOKENS)
        return response
