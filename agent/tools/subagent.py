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
    from . import BASE_HANDLERS, BASE_TOOLS

    if not isinstance(description, str) or not description.strip():
        return "Error: task description must be a non-empty string"

    # 子 Agent 只收到本次委派的描述。文件工具仍然在同一个工作目录里操作。
    messages = [{"role": "user", "content": description}]
    for _ in range(30):
        response = client.messages.create(
            model=MODEL, system=SUB_SYSTEM, messages=messages,
            tools=BASE_TOOLS, max_tokens=8000,
        )
        messages.append({"role": "assistant", "content": response.content})
        tool_calls = [block for block in response.content if block.type == "tool_use"]
        if response.stop_reason == "max_tokens" or not tool_calls:
            # 只取最后一次回复里的文本。局部列表 messages 不会返回给主 Agent。
            summary = "\n".join(block.text for block in response.content if block.type == "text")
            return summary or "Error: Subagent returned no final summary"

        results = []
        for block in tool_calls:
            # 就算模型发出了 task 或 todo_write 请求，基础工具表里也找不到执行函数。
            denial_reason = trigger_hooks("PreToolUse", block)
            handler = BASE_HANDLERS.get(block.name)
            if denial_reason is not None:
                output = f"Permission denied: {denial_reason}"
            elif handler is None:
                output = f"Error: Tool unavailable to subagent: {block.name}"
            else:
                output = handler(**block.input)
                trigger_hooks("PostToolUse", block, output)

            results.append({"type": "tool_result", "tool_use_id": block.id, "content": output})
        messages.append({"role": "user", "content": results})

    return "Error: Subagent reached the 30-round limit without a final summary"
