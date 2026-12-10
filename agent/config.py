# 这里准备客户端、模型 ID 和子 Agent 的系统提示词。主 Agent 的提示词在 prompt.py 组装。
# agent_loop 调用 client.messages.create(...) 时才会发起模型请求。
import os

from anthropic import Anthropic
from dotenv import load_dotenv

from .settings import SETTINGS, read_prompt

# 导入本模块时，把 .env 的键和值读进 os.environ（进程的环境变量字典）。
# override=True 表示 .env 和当前环境里都有同名设置时，优先用 .env 的值。
load_dotenv(override=True)

# 有自定义接口地址时，清除环境中的旧认证令牌。令牌不存在时，pop 会返回 None。
base_url = os.getenv("ANTHROPIC_BASE_URL", SETTINGS["model"]["base_url"])
if base_url:
    os.environ.pop("ANTHROPIC_AUTH_TOKEN", None)

# Anthropic 是项目使用的 Python SDK 提供的客户端。它会从环境变量取认证配置。
# 没有自定义地址时使用 SDK 的默认地址。
client = Anthropic(base_url=base_url or None)

# 延续 .env 的优先级，YAML 可为未设置环境变量的会话提供模型 ID。
MODEL = os.getenv("MODEL_ID", SETTINGS["model"]["id"])
if not MODEL.strip():
    raise ValueError("Set MODEL_ID in .env or model.id in config.yaml")
# 可选。未配置时，429/529 重试继续使用 MODEL。
FALLBACK_MODEL = os.getenv("FALLBACK_MODEL_ID", SETTINGS["model"]["fallback_id"]).strip() or None
SUB_SYSTEM = read_prompt("subagent", workspace=os.getcwd())
