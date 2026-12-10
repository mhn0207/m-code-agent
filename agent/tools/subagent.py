from ..settings import SETTINGS


TOOL = {
    "name": "task",
    "description": "Delegate a complex subtask to a subagent. Include the goal and context. Returns a final summary.",
    "input_schema": {
        "type": "object",
        "properties": {"description": {"type": "string", "minLength": 1}},
        "required": ["description"],
    },
}


def spawn_subagent(description: str) -> str:
    # 等 task 真正被调用时再导入。工具注册表在导入本文件时还在初始化。
    from ..config import MODEL, SUB_SYSTEM, client
    from ..hooks import trigger_hooks
    from . import BASE_HANDLERS, SUBAGENT_TOOLS, SUBAGENT_TOOL_NAMES

    if not isinstance(description, str) or not description.strip():
        return "Error: task description must be a non-empty string"

    # 子 Agent 只收到本次委派的描述。文件工具仍然在同一个工作目录里操作。
    messages = [{"role": "user", "content": description}]
    max_rounds = SETTINGS["subagent"]["max_rounds"]
    for _ in range(max_rounds):
        response = client.messages.create(
            model=MODEL, system=SUB_SYSTEM, messages=messages,
            tools=SUBAGENT_TOOLS, max_tokens=SETTINGS["model"]["subagent_max_tokens"],
        )
        messages.append({"role": "assistant", "content": response.content})
        tool_calls = [block for block in response.content if block.type == "tool_use"]
        if response.stop_reason == "max_tokens" or not tool_calls:
            # 只取最后一次回复里的文本。局部列表 messages 不会返回给主 Agent。
            summary = "\n".join(block.text for block in response.content if block.type == "text")
            return summary or "Error: Subagent returned no final summary"

        results = []
        for block in tool_calls:
            if block.name not in SUBAGENT_TOOL_NAMES:
                output = f"Error: Tool unavailable to subagent: {block.name}"
            else:
                denial_reason = trigger_hooks("PreToolUse", block)
                if denial_reason is not None:
                    output = f"Permission denied: {denial_reason}"
                else:
                    output = BASE_HANDLERS[block.name](**block.input)
                    trigger_hooks("PostToolUse", block, output)

            results.append({"type": "tool_result", "tool_use_id": block.id, "content": output})
        messages.append({"role": "user", "content": results})

    return f"Error: Subagent reached the {max_rounds}-round limit without a final summary"
