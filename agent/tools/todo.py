# 任务清单只留在当前进程的内存中。每次调用都会用新清单替换旧清单。
CURRENT_TODOS: list[dict] = []
STATUS_ICONS = {"pending": " ", "in_progress": "▸", "completed": "✓"}

TOOL = {
    "name": "todo_write",
    "description": "Replace the current task list with a plan and track progress as tasks are completed.",
    "input_schema": {
        "type": "object",
        "properties": {
            "todos": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "content": {"type": "string"},
                        "status": {"type": "string", "enum": list(STATUS_ICONS)},
                    },
                    "required": ["content", "status"],
                },
            },
        },
        "required": ["todos"],
    },
}


def run_todo_write(todos: list[dict]) -> str:
    global CURRENT_TODOS
    if not isinstance(todos, list):
        return "Error: todos must be a list"

    # 先检查每项并准备显示文本。遇到无效的条目时，原任务清单仍可继续使用。
    lines = ["\n## Current Tasks"]
    for todo in todos:
        if not isinstance(todo, dict) or not isinstance(todo.get("content"), str):
            return "Error: each todo must contain a content string"
        status = todo.get("status")
        if not isinstance(status, str) or status not in STATUS_ICONS:
            return "Error: status must be pending, in_progress, or completed"
        lines.append(f"  [{STATUS_ICONS[status]}] {todo['content']}")

    CURRENT_TODOS = todos
    print("\n".join(lines))
    return f"Updated {len(CURRENT_TODOS)} tasks"
