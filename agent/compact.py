# s08 的压缩逻辑。每次准备请求模型时，loop.py 会把当前 messages 交给这里处理。
# 大结果落盘、裁中间消息、缩短旧结果都在本地完成。需要摘要时，由主循环传入模型调用函数。
import json
import logging
from pathlib import Path
from uuid import uuid4

from anthropic import APIError

from .settings import SETTINGS


logger = logging.getLogger(__name__)
COMPACTION = SETTINGS["compaction"]
TOKEN_THRESHOLD = COMPACTION["token_threshold"]
KEEP_RECENT_TOOL_RESULTS = COMPACTION["keep_recent_tool_results"]
MAX_SUMMARY_FAILURES = COMPACTION["max_summary_failures"]

TOOL = {
    "name": "compact",
    "description": "Summarize the conversation to free context while keeping the current task and constraints.",
    "input_schema": {"type": "object", "properties": {}},
}


def _write_artifact(relative: Path, content: str) -> None:
    from .tools.files import safe_path

    path = safe_path(relative.as_posix())
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8", newline="\n") as output:
        output.write(content)


def _json(value) -> str:
    # 模型回复使用 SDK 对象，工具结果使用字典。导出 JSON 时把 SDK 对象也转成字典。
    return json.dumps(value, ensure_ascii=False, default=lambda block: block.model_dump(mode="json"))


def _tool_results(message):
    # 接口用 role="user" 承载工具结果。普通用户输入通常是字符串，
    # 工具结果则是带 type="tool_result" 的块。保留下标，后面可以只替换对应的块。
    content = message.get("content")
    if message["role"] != "user" or not isinstance(content, list):
        return []
    return [(i, block) for i, block in enumerate(content)
            if isinstance(block, dict) and block.get("type") == "tool_result"]


def _tail_boundary(messages, start):
    # 尾部如果从一条工具结果开始，往前保留发出请求的 assistant 消息。
    while start > 0 and _tool_results(messages[start]):
        start -= 1
    return start


def tool_result_budget(messages, max_bytes=COMPACTION["tool_result_budget_bytes"]):
    # 每次只检查最后一条消息里的整批结果。例如一次读两个文件，分别返回 180 KB 和 90 KB，
    # 合计超过 200,000 字节，就先把 180 KB 的结果存到文件里。
    if not messages:
        return messages

    last = messages[-1]
    ranked = []
    for index, block in _tool_results(last):
        text = block.get("content", "")
        if not isinstance(text, str):
            text = _json(text)
        # 按 UTF-8 的字节数算，例如一个「中」是 1 个字符、3 个字节。
        ranked.append((len(text.encode("utf-8")), index, text))

    total = sum(size for size, _, _ in ranked)
    if total <= max_bytes:
        return messages

    content = last["content"].copy()
    for size, index, text in sorted(ranked, reverse=True):
        if total <= max_bytes:
            break
        if text.startswith("<persisted-output "):
            continue
        # 完整输出写入文件。模型收到路径和预览，需要更多内容时可以再读取。
        relative = Path(SETTINGS["paths"]["tool_results"]) / f"{uuid4().hex}.txt"
        preview_text = text[:COMPACTION["tool_result_preview_chars"]]
        preview = f'<persisted-output path="{relative.as_posix()}">\n{preview_text}\n</persisted-output>'
        preview_size = len(preview.encode("utf-8"))
        # 路径和标记也占字节。只有预览更短且文件写入成功，才替换原结果。
        if preview_size >= size:
            continue
        try:
            _write_artifact(relative, text)
        except (OSError, ValueError) as exc:
            logger.warning("[压缩] 工具结果保存失败，保留原内容 %s", exc)
            break
        # 复制消息块再改，原始记录继续留给 transcript。tool_use_id 保持原值。
        content[index] = {**content[index], "content": preview}
        total -= size - preview_size

    return [*messages[:-1], {**last, "content": content}]


def snip_compact(messages, max_messages=COMPACTION["max_messages"]):
    if len(messages) <= max_messages:
        return messages

    # 默认取前 3 条和最后 47 条。中间用一条消息标记省略了多少条。
    # 切口碰到工具调用与结果之间时多留对应消息，避免只保留请求或只保留结果。
    head_end = 3
    while head_end < len(messages) and _tool_results(messages[head_end]):
        head_end += 1
    tail_start = _tail_boundary(messages, len(messages) - (max_messages - 3))
    if tail_start <= head_end:
        return messages
    marker = {"role": "user", "content": f"[snipped {tail_start - head_end} messages from conversation middle]"}
    return [*messages[:head_end], marker, *messages[tail_start:]]


def micro_compact(messages):
    # 最新一批结果可能还没交给模型，整批保留。其余结果仍从后往前数，
    # 保留指定数量的新结果，按长度阈值缩短更早的结果。
    compacted = messages.copy()
    seen = 0
    for index in range(len(messages) - 1, -1, -1):
        message = messages[index]
        content = None
        results = _tool_results(message)
        latest_batch = seen == 0
        for block_index, block in reversed(results):
            seen += 1
            text = block.get("content", "")
            if latest_batch or seen <= KEEP_RECENT_TOOL_RESULTS or len(str(text)) <= COMPACTION["old_tool_result_max_chars"]:
                continue
            replacement = "[Earlier tool result compacted. Re-run if needed.]"
            if isinstance(text, str) and text.startswith("<persisted-output "):
                # 已落盘的结果去掉预览即可。留下路径，模型仍能找到完整输出。
                replacement = text.split("\n", 1)[0] + "</persisted-output>"
            # 逐层复制要改的列表和字典。原始记录与当前历史共享旧消息，这样改动只影响当前历史。
            if content is None:
                content = message["content"].copy()
            content[block_index] = {**block, "content": replacement}
        if content is not None:
            compacted[index] = {**message, "content": content}
    return compacted


def estimate_token_count(messages):
    # 用当前消息序列化后的 UTF-8 字节数除以 4，粗略估算 token。
    # 这里用于决定是否主动压缩。模型接口仍可能因为实际请求过长而拒绝。
    return len(_json(messages).encode("utf-8")) // 4


def is_context_size_error(error) -> bool:
    # 接口可能用 413 表示请求体过大，也可能在 400 的错误信息中说明上下文超长。
    # 例如参数有误的普通 400 会直接交给主循环抛出。
    if error.status_code == 413:
        return True
    message = str(error).lower()
    return error.status_code == 400 and any(phrase in message for phrase in (
        "prompt is too long", "prompt too long", "prompt_too_long", "context_length_exceeded", "maximum context length",
    ))


class Compaction:
    # 一个 CLI 会话共用一个实例。transcript 保留收到的消息，messages 是准备发给模型的历史。
    # 摘要和裁剪标记通过切片写进 messages，后续的本地存档继续使用 transcript。
    def __init__(self, messages=()):
        self.transcript = list(messages)
        self.summary_failures = 0

    def record(self, messages, message):
        # 新消息进入这两份列表，裁剪时只换掉 messages 中相应的条目。
        messages.append(message)
        self.transcript.append(message)

    def _save_transcript(self) -> bool:
        # 每次存档写一个独立的 JSONL 文件。每行是一条消息，可以按会话顺序逐条读取。
        path = Path(SETTINGS["paths"]["transcripts"]) / f"{uuid4().hex}.jsonl"
        try:
            _write_artifact(path, "".join(f"{_json(message)}\n" for message in self.transcript))
        except (OSError, ValueError) as exc:
            logger.warning("[压缩] 对话存档失败 %s", exc)
            return False
        logger.info("[压缩] 完整对话已保存到 %s", path.as_posix())
        return True

    def _summary(self, source, summarize):
        # 空摘要和 API 错误都算失败。成功一次就清零，达到连续失败上限后本会话跳过摘要请求。
        if self.summary_failures >= MAX_SUMMARY_FAILURES:
            return ""
        try:
            summary = summarize(source).strip()
            if summary:
                self.summary_failures = 0
                return summary
        except APIError as exc:
            logger.warning("[压缩] 摘要请求失败 %s", exc)
        self.summary_failures += 1
        return ""

    def compact_history(self, messages, summarize) -> bool:
        # 自动压缩和模型主动调用 compact 都走这里。先归档原始记录，再根据当前历史生成摘要。
        # 写档或生成摘要失败时直接返回 False，调用方可以继续使用已做过本地预处理的历史。
        if self.summary_failures >= MAX_SUMMARY_FAILURES or not self._save_transcript():
            return False
        summary = self._summary(_json(messages), summarize)
        if not summary:
            return False
        # 改的是列表里的内容。main.py 持有的 history 和主循环的 messages 仍指向同一份列表。
        messages[:] = [{"role": "user", "content": f"[Compacted]\n\n{summary}"}]
        return True

    def reactive_compact(self, messages, summarize) -> bool:
        if not self._save_transcript():
            return False
        # 能切出尾部时，保留最近几条，只总结它们之前的消息。
        # 如果切口已经退到开头，就把当前历史作为摘要材料，重试时只带摘要。
        tail_start = _tail_boundary(messages, max(0, len(messages) - COMPACTION["reactive_keep_tail_messages"]))
        source = _json(messages[:tail_start] or messages)
        # 摘要材料超出限额时保留首尾，额度优先分给较新的对话。
        limit = COMPACTION["reactive_source_max_chars"]
        if len(source) > limit:
            head_chars = limit // 4
            tail_chars = limit - head_chars
            source = f"{source[:head_chars]}\n[Middle omitted]\n{source[-tail_chars:]}"
        summary = self._summary(source, summarize)
        tail = messages[tail_start:] if tail_start else []
        if not summary:
            # 摘要请求失败也能裁剪。没有可保留的尾部时，至少带上截短的原始输入。
            summary = "Earlier context omitted. Continue from the remaining messages." if tail else source
        messages[:] = [{"role": "user", "content": f"[Reactive compact]\n\n{summary}"}, *tail]
        return True
