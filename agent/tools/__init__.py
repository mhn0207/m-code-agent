# 这个文件把各工具的说明和执行函数集中起来，agent_loop 从这里取用。
from ..compact import TOOL as COMPACT_TOOL
from ..settings import select_tools
from .bash import BACKGROUND_TOOL as BACKGROUND_BASH_TOOL
from .bash import TOOL as BASH_TOOL, run_bash
from .files import EDIT_TOOL, GLOB_TOOL, READ_TOOL, WRITE_TOOL, run_edit, run_glob, run_read, run_write
from .skills import TOOL as LOAD_SKILL_TOOL, load_skill
from .subagent import TOOL as SUBAGENT_TOOL, spawn_subagent
from .tasks import TASK_HANDLERS, TASK_TOOLS
from .todo import TOOL as TODO_TOOL, run_todo_write

# TOOLS 是发给模型的工具说明列表。模型用它了解有哪些工具、每个工具需要哪些参数。
# 例如 GLOB_TOOL 里写着名字是 "glob"，需要一个字符串参数 pattern。
FILE_TOOLS = [READ_TOOL, WRITE_TOOL, EDIT_TOOL, GLOB_TOOL]
BASE_TOOLS = [BASH_TOOL, *FILE_TOOLS]
SUBAGENT_TOOLS = select_tools(BASE_TOOLS, "subagent")
SUBAGENT_TOOL_NAMES = frozenset(tool["name"] for tool in SUBAGENT_TOOLS)
# compact 在这里向模型声明参数。它需要当前历史，主循环收齐本批结果后会直接处理它。
TOOLS = [BACKGROUND_BASH_TOOL, *FILE_TOOLS, TODO_TOOL, SUBAGENT_TOOL, LOAD_SKILL_TOOL, COMPACT_TOOL, *TASK_TOOLS]

# BASE_HANDLERS 把五个基础工具的名字对应到实际执行的函数。
# 例如 GLOB_TOOL["name"] 就是键 "glob"，取到的值是函数 run_glob，等传参时才真正运行。
BASE_HANDLERS = {
    BASH_TOOL["name"]: run_bash,
    READ_TOOL["name"]: run_read,
    WRITE_TOOL["name"]: run_write,
    EDIT_TOOL["name"]: run_edit,
    GLOB_TOOL["name"]: run_glob,
}

# 子 Agent 只使用上面的基础表。主 Agent 还可以维护任务清单、委派、加载技能和保存跨会话任务。
TOOL_HANDLERS = {
    **BASE_HANDLERS,
    TODO_TOOL["name"]: run_todo_write,
    SUBAGENT_TOOL["name"]: spawn_subagent,
    LOAD_SKILL_TOOL["name"]: load_skill,
    **TASK_HANDLERS,
}
