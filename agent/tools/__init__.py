from .bash import TOOL, run_bash

TOOLS = [TOOL]
TOOL_HANDLERS = {TOOL["name"]: run_bash}
