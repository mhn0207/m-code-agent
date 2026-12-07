# 这个文件把各工具的说明和执行函数集中起来，agent_loop 从这里取用。
from .bash import TOOL as BASH_TOOL, run_bash
from .files import EDIT_TOOL, GLOB_TOOL, READ_TOOL, WRITE_TOOL, run_edit, run_glob, run_read, run_write
from .todo import TOOL as TODO_TOOL, run_todo_write

# TOOLS 是发给模型的工具说明列表。模型用它了解有哪些工具、每个工具需要哪些参数。
# 例如 GLOB_TOOL 里写着名字是 "glob"，需要一个字符串参数 pattern。
TOOLS = [BASH_TOOL, READ_TOOL, WRITE_TOOL, EDIT_TOOL, GLOB_TOOL, TODO_TOOL]

# TOOL_HANDLERS 是程序自己用的查找表，把每个工具名对应到实际执行的函数。
# 例如 GLOB_TOOL["name"] 就是键 "glob"，取到的值是函数 run_glob，等传参时才真正运行。
TOOL_HANDLERS = {
    BASH_TOOL["name"]: run_bash,
    READ_TOOL["name"]: run_read,
    WRITE_TOOL["name"]: run_write,
    EDIT_TOOL["name"]: run_edit,
    GLOB_TOOL["name"]: run_glob,
    TODO_TOOL["name"]: run_todo_write,
}
