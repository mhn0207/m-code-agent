# bash 是模型看到的工具名。具体用哪个命令解释器（执行命令字符串的程序）由操作系统决定。
import os
import re
import subprocess

# 第一组在整段命令文本里查找指定片段，第二组按 Windows 命令名称匹配。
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
    # pattern 是正则表达式，也就是一条文本匹配规则。它允许名称后带 .exe、.com 等后缀。
    # 两端的限制让名称作为一个完整词匹配，re.escape(name) 让名称按原文字面解释。
    pattern = rf"(?<![\w.-]){re.escape(name)}(?:\.(?:exe|com|bat|cmd))?(?![\w.-])"
    # IGNORECASE 忽略大小写。找到匹配时，search 返回匹配对象，否则返回 None。
    return re.search(pattern, command, re.IGNORECASE) is not None


def check_deny_list(command: str) -> str | None:
    # 权限检查和工具函数共用这张表。命中时返回可读的拒绝原因，否则返回 None。
    if not isinstance(command, str):
        raise ValueError("command 必须是字符串")
    # casefold() 统一大小写，接下来可以直接用 in 查找指定片段。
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
        # subprocess.run 会启动并等待一个子进程。shell=True 把命令交给系统的命令解释器。
        # cwd 指定从哪里运行。capture_output 把正常输出 stdout 和错误输出 stderr 都收下来。
        # text=True 把输出转换成字符串。超过 120 秒会抛出 TimeoutExpired。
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
