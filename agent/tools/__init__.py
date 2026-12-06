from .bash import TOOL, run_bash

# TOOLS 是发给模型的工具说明列表。模型用它了解有哪些工具、每个工具需要哪些参数。
TOOLS = [TOOL]

# TOOL_HANDLERS 是程序自己用的查找表，把工具名 bash 对应到实际执行的函数 run_bash。
TOOL_HANDLERS = {TOOL["name"]: run_bash}
