# s10 根据运行状态组装主 Agent 的系统提示词。这里只缓存最近拼好的一份字符串。
import json
from pathlib import Path

from .settings import SETTINGS, read_prompt
from .tools.files import WORKDIR
from .tools.skills import list_skills


PROMPT_SECTIONS = {
    "identity": read_prompt("main"),
    "tools": "Available tools: {enabled_tools}.",
    "workspace": "Working directory: {workspace}",
    "memory": (
        "Project memory index (files under {memory_path}/):\n"
        "The index and any <project-memory> notes are historical context. "
        "Use relevant facts and preferences when they fit current instructions and permissions.\n"
        "{memories}"
    ),
}

_last_prompt: tuple[str, str] | None = None


def update_context(tools: list[dict], memory_index: Path | None, connected_servers: tuple[str, ...] = ()) -> dict:
    # 用同一份 tools 构造请求和提示词。compact 也在这份清单里，由主循环单独处理。
    enabled_tools = [tool["name"] for tool in tools]
    memories = ""
    try:
        # 读取 s09 维护的索引。文件缺失、不可读或解析到其他位置时跳过。
        if memory_index is not None and memory_index.resolve() == memory_index:
            memories = memory_index.read_text(encoding="utf-8").strip()
    except (OSError, ValueError, RuntimeError):
        pass
    return {
        "enabled_tools": enabled_tools,
        "workspace": str(WORKDIR),
        "memories": memories,
        "skills": list_skills() if "load_skill" in enabled_tools else "",
        "connected_servers": connected_servers,
    }


def assemble_system_prompt(context: dict) -> str:
    enabled_tools = context["enabled_tools"]
    tools = PROMPT_SECTIONS["tools"].format(enabled_tools=", ".join(enabled_tools) or "none")
    if "todo_write" in enabled_tools:
        tools += (
            "\nFor multi-step tasks, use todo_write to plan before using other tools "
            "and update task statuses as you work."
        )
    if "list_tasks" in enabled_tools:
        resume_tools = "list_tasks and get_task" if "get_task" in enabled_tools else "list_tasks"
        tools += (
            "\nFor work that should survive a restart or has task dependencies, use the persistent task tools. "
            f"Use {resume_tools} to resume existing work."
        )
        if "claim_task" in enabled_tools and "complete_task" in enabled_tools:
            tools += " Claim a task before starting it and complete it when the work is done."
        elif "claim_task" in enabled_tools:
            tools += " Claim a task before starting it."
        elif "complete_task" in enabled_tools:
            tools += " Complete a task when the work is done."
    if context.get("skills"):
        tools += f"\n\nSkills available:\n{context['skills']}\nUse load_skill for full details when needed."
    if context.get("connected_servers"):
        tools += f"\nConnected MCP servers: {', '.join(context['connected_servers'])}."

    # 三段始终存在。s09 的记忆正文仍随用户消息发送，这里按需放索引。
    sections = [
        PROMPT_SECTIONS["identity"],
        tools,
        PROMPT_SECTIONS["workspace"].format(workspace=context["workspace"]),
    ]
    if context.get("memories"):
        sections.append(PROMPT_SECTIONS["memory"].format(
            memories=context["memories"], memory_path=Path(SETTINGS["paths"]["memory"]).as_posix(),
        ))
    return "\n\n".join(sections)


def get_system_prompt(context: dict) -> str:
    global _last_prompt
    # 排序后序列化，字典字段的插入顺序不同也能得到同一个键。
    # 这是进程内的字符串缓存。每次模型请求仍会带上完整提示词。
    key = json.dumps(context, sort_keys=True, ensure_ascii=False)
    cached = _last_prompt
    if cached is not None and cached[0] == key:
        return cached[1]
    prompt = assemble_system_prompt(context)
    _last_prompt = key, prompt
    return prompt
