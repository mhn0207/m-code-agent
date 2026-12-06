import os
import subprocess

# 这是发给模型的工具说明。input_schema 规定参数要用什么格式传进来。
# 这里要求参数是一个对象，其中必须有一个叫 command 的字符串字段。
TOOL = {
    "name": "bash",
    "description": "Run a shell command.",
    "input_schema": {
        "type": "object",
        "properties": {"command": {"type": "string"}},
        "required": ["command"],
    },
}


def run_bash(command: str) -> str:
    # 检查命令文本里是否包含列表中的片段，命中任意一项就直接返回提示。
    dangerous = ["rm -rf /", "sudo", "shutdown", "reboot", "> /dev/"]
    if any(d in command for d in dangerous):
        return "Error: Dangerous command blocked"
    try:
        # 让系统的命令解释器在当前目录执行命令，最多等待 120 秒。
        # capture_output 收集正常输出和错误输出，text=True 让 Python 返回字符串。
        r = subprocess.run(command, shell=True, cwd=os.getcwd(),
                           capture_output=True, text=True, timeout=120)
        # 拼接两种输出并去掉首尾空白。最多保留 50,000 个字符，空输出也返回一条提示。
        out = (r.stdout + r.stderr).strip()
        return out[:50000] if out else "(no output)"
    except subprocess.TimeoutExpired:
        # 把超时变成工具结果，模型收到后就能知道发生了什么。
        return "Error: Timeout (120s)"
    except (FileNotFoundError, OSError) as e:
        # 例如找不到用于执行命令的程序时，把系统报错文本交回给模型。
        return f"Error: {e}"
