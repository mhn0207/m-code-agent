import os
import re
import subprocess

DENY_LIST = (
    "rm -rf /", "sudo", "shutdown", "reboot", "mkfs", "dd if=", "> /dev/",
)
WINDOWS_DENY_COMMANDS = (
    "format", "diskpart", "format-volume", "clear-disk", "stop-computer", "restart-computer",
)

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


def has_command_name(command: str, name: str) -> bool:
    # 按完整名称匹配，例如 FORMAT.COM。这里检查命令文本，适合演示规则。
    pattern = rf"(?<![\w.-]){re.escape(name)}(?:\.(?:exe|com|bat|cmd))?(?![\w.-])"
    return re.search(pattern, command, re.IGNORECASE) is not None


def check_deny_list(command: str) -> str | None:
    if not isinstance(command, str):
        raise ValueError("command 必须是字符串")
    lowered = command.casefold()
    for pattern in DENY_LIST:
        if pattern in lowered:
            return f"命令包含拒绝列表中的内容 {pattern!r}"
    for name in WINDOWS_DENY_COMMANDS:
        if has_command_name(command, name):
            return f"命令 {name!r} 在拒绝列表中"
    return None


def run_bash(command: str) -> str:
    # 直接调用 run_bash 时也会使用同一张拒绝表。
    if check_deny_list(command) is not None:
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
