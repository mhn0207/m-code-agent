import os

from anthropic import Anthropic
from dotenv import load_dotenv

# 把 .env 里的设置读进环境变量。override=True 让文件里的同名设置优先。
load_dotenv(override=True)

# 有自定义接口地址时，清除环境中的旧认证令牌。令牌不存在时，pop 会返回 None。
if os.getenv("ANTHROPIC_BASE_URL"):
    os.environ.pop("ANTHROPIC_AUTH_TOKEN", None)

# Anthropic 客户端负责向模型接口发请求。地址未设置时，客户端使用默认地址。
client = Anthropic(base_url=os.getenv("ANTHROPIC_BASE_URL"))

# MODEL_ID 是必填项。缺少这个环境变量时，Python 会报 KeyError。
MODEL = os.environ["MODEL_ID"]

# 系统提示词会随每次请求发给模型。os.getcwd() 取程序当前所在的目录。
SYSTEM = (
    f"You are a coding agent at {os.getcwd()}. Use tools to solve tasks. Act, don't explain. "
    "Always respond to the user in Simplified Chinese, regardless of the language of their input. "
    "Preserve code, commands, file paths, and original error messages where needed. "
    "If a tool operation is denied, respect the decision and do not retry it through another tool or command."
)
