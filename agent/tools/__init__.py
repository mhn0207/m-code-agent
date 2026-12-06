from .bash import TOOL as BASH_TOOL, run_bash
from .files import EDIT_TOOL, GLOB_TOOL, READ_TOOL, WRITE_TOOL, run_edit, run_glob, run_read, run_write

# TOOLS 是发给模型的工具说明列表。模型用它了解有哪些工具、每个工具需要哪些参数。
TOOLS = [BASH_TOOL, READ_TOOL, WRITE_TOOL, EDIT_TOOL, GLOB_TOOL]

# TOOL_HANDLERS 是程序自己用的查找表，把每个工具名对应到实际执行的函数。
TOOL_HANDLERS = {
    BASH_TOOL["name"]: run_bash,
    READ_TOOL["name"]: run_read,
    WRITE_TOOL["name"]: run_write,
    EDIT_TOOL["name"]: run_edit,
    GLOB_TOOL["name"]: run_glob,
}
