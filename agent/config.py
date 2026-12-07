# 这里准备客户端、模型 ID 和子 Agent 的系统提示词。主 Agent 的提示词在 prompt.py 组装。
# agent_loop 调用 client.messages.create(...) 时才会发起模型请求。
import os

from anthropic import Anthropic
from dotenv import load_dotenv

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
# 可选。未配置时，429/529 重试继续使用 MODEL。
FALLBACK_MODEL = (os.getenv("FALLBACK_MODEL_ID") or "").strip() or None

SUB_SYSTEM = (
    f"You are a coding subagent working at {os.getcwd()}. Complete the assigned task directly without delegating. "
    "Return a concise final summary in Simplified Chinese. "
    "If a tool operation is denied, respect the decision and do not retry it through another tool or command."
)
