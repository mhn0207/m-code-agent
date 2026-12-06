import logging

from .tools.bash import check_deny_list
from .tools.files import safe_path


logger = logging.getLogger(__name__)

def targets_existing_file(args: dict) -> bool:
    # safe_path 会直接拒绝项目外的路径，只有项目内已有文件才进入确认环节。
    return safe_path(args["path"]).is_file()


PERMISSION_RULES = [
    {
        "tools": ("write_file", "edit_file"),
        "check": targets_existing_file,
        "message": "将修改项目里已有的文件",
    },
    {
        "tools": ("bash",),
        # Windows shell 命令可以通过重定向写文件，因此每次调用都需要确认。
        "check": lambda _: True,
        "message": "将执行 Windows 命令",
    },
]


def check_rules(tool_name: str, args: dict) -> str | None:
    for rule in PERMISSION_RULES:
        if tool_name in rule["tools"] and rule["check"](args):
            return rule["message"]
    return None


def ask_user(tool_name: str, args: dict, reason: str) -> str:
    print(f"\n[需要确认] {reason}")
    print(f"   工具 {tool_name}({args})")
    try:
        choice = input("   是否允许？[y/N] ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        print()
        return "deny"
    return "allow" if choice in ("y", "yes") else "deny"


def block_tool(tool_name: str, reason: str) -> str:
    print(f"\n[已阻止] {reason}")
    logger.info("[权限] %s 已阻止，原因 %s", tool_name, reason)
    return reason


def check_permission(tool_name: str, args: dict) -> str | None:
    # 返回 None 表示可以执行，返回文字表示拒绝及其原因。
    try:
        if tool_name == "bash":
            reason = check_deny_list(args["command"])
            if reason is not None:
                return block_tool(tool_name, reason)

        reason = check_rules(tool_name, args)
    except (KeyError, OSError, TypeError, ValueError) as exc:
        return block_tool(tool_name, str(exc))

    if reason is None:
        return None

    decision = ask_user(tool_name, args, reason)
    logger.info("[权限] %s 审批结果 %s，原因 %s", tool_name, decision, reason)
    return reason if decision == "deny" else None
