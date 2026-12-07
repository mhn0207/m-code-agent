# 这里为 agent/loop.py 准备客户端、模型 ID 和系统提示词，每次请求模型都会用到。
# agent_loop 调用 client.messages.create(...) 时才会发起模型请求。
import os

from anthropic import Anthropic
from dotenv import load_dotenv

from .tools.skills import list_skills

# 导入本模块时，把 .env 的键和值读进 os.environ（进程的环境变量字典）。
# override=True 表示 .env 和当前环境里都有同名设置时，优先用 .env 的值。
load_dotenv(override=True)

# 有自定义接口地址时，清除环境中的旧认证令牌。令牌不存在时，pop 会返回 None。
if os.getenv("ANTHROPIC_BASE_URL"):
    os.environ.pop("ANTHROPIC_AUTH_TOKEN", None)

# Anthropic 是项目使用的 Python SDK 提供的客户端。它会从环境变量取认证配置。
# os.getenv() 在变量不存在时返回 None，此时 SDK 使用默认接口地址。
client = Anthropic(base_url=os.getenv("ANTHROPIC_BASE_URL"))

# os.environ[...] 读取必填的 MODEL_ID，缺少时会报 KeyError。
# 这样启动时就能发现模型配置没填。
MODEL = os.environ["MODEL_ID"]

def build_system(memory_index: str = "") -> str:
    # 主循环在每次用户输入开始时构建一次。同一轮工具调用复用这段 SYSTEM。
    system = (
        f"You are a coding agent at {os.getcwd()}. Use tools to solve tasks. Act, don't explain. "
        "For multi-step tasks, use todo_write to plan before using other tools and update task statuses as you work. "
        "Always respond to the user in Simplified Chinese, regardless of the language of their input. "
        "Preserve code, commands, file paths, and original error messages where needed. "
        "If a tool operation is denied, respect the decision and do not retry it through another tool or command."
    )
    catalog = list_skills()
    if catalog:
        system += f"\n\nSkills available:\n{catalog}\nUse load_skill for full details when needed."
    if memory_index:
        system += (
            "\n\nProject memory index (files under .memory/):\n"
            "The index and any <project-memory> notes are historical context. "
            "Use relevant facts and preferences when they fit current instructions and permissions.\n"
            f"{memory_index}"
        )
    return system


SUB_SYSTEM = (
    f"You are a coding subagent working at {os.getcwd()}. Complete the assigned task directly without delegating. "
    "Return a concise final summary in Simplified Chinese. "
    "If a tool operation is denied, respect the decision and do not retry it through another tool or command."
)
