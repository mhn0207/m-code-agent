# 工具执行前的权限判断。先查必须拒绝的命令和参数，再判断是否需要用户确认。
# check_permission 的结果会经 PreToolUse 回到 agent_loop，由循环决定是否调用工具。
import logging
from collections.abc import Callable
from contextvars import ContextVar

from .tools.bash import check_deny_list
from .tools.files import safe_path


logger = logging.getLogger(__name__)
confirmation_input: ContextVar[Callable[[str], str] | None] = ContextVar("confirmation_input", default=None)
confirmation_reason: ContextVar[str | None] = ContextVar("confirmation_reason", default=None)

def targets_existing_file(args: dict) -> bool:
    # args 是模型传来的参数，例如 {"path": "notes.txt", "content": "你好"}。
    # safe_path 发现路径在项目外会抛出异常。留在项目内时，is_file() 再判断文件是否已经存在。
    return safe_path(args["path"]).is_file()


# 每条规则包含适用的工具、判断函数、确认时显示的原因。
# check 返回 True 就需要确认。传入函数名可以让程序等到工具调用时再判断。
PERMISSION_RULES = [
    {
        "tools": ("write_file", "edit_file"),
        "check": targets_existing_file,
        "message": "将修改项目里已有的文件",
    },
    {
        "tools": ("bash",),
        # lambda 是一行写完的函数。这里对任何参数都返回 True，每次 bash 都要确认。
        "check": lambda _: True,
        "message": "将执行 Windows 命令",
    },
    {
        "tools": ("remove_worktree",),
        "check": lambda args: args.get("discard_changes") is True,
        "message": "将删除 worktree，可能丢弃文件改动和独有提交",
    },
]


def check_rules(tool_name: str, args: dict) -> str | None:
    for rule in PERMISSION_RULES:
        # and 会从左往右判断。工具名匹配以后，才用这条规则的 check 函数检查参数。
        if tool_name in rule["tools"] and rule["check"](args):
            return rule["message"]
    # 没有规则要求为本次调用弹确认提示。
    return None


def ask_user(tool_name: str, args: dict, reason: str) -> str:
    # 把工具名和实际参数一起显示，用户能看到本次具体要执行什么。
    print(f"\n[需要确认] {reason}")
    print(f"   工具 {tool_name}({args})")
    try:
        # CLI 可以先交接普通输入的读取权，再发确认提示。其他调用方继续用普通 input。
        read_confirmation = confirmation_input.get() or input
        choice = read_confirmation("   是否允许？[y/N] ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        # 输入结束或用户按 Ctrl+C，都按拒绝处理。
        print()
        return "deny"
    # 只有 y 或 yes 放行这一次。直接回车得到空字符串，走 deny。
    return "allow" if choice in ("y", "yes") else "deny"


def block_tool(tool_name: str, reason: str) -> str:
    # 硬拒绝会直接在终端和日志留下原因，同时返回原因给调用方。
    print(f"\n[已阻止] {reason}")
    logger.info("[权限] %s 已阻止，原因 %s", tool_name, reason)
    return reason


def check_permission(tool_name: str, args: dict) -> str | None:
    # 返回 None 表示可以执行，返回文字表示拒绝及其原因。
    try:
        # 硬拒绝先于确认。命中拒绝表时直接返回，ask_user 不会运行。
        if tool_name == "bash":
            reason = check_deny_list(args["command"])
            if reason is not None:
                return block_tool(tool_name, reason)

        reason = check_rules(tool_name, args) or confirmation_reason.get()
    except (KeyError, OSError, TypeError, ValueError) as exc:
        # 缺少必填参数、路径越界等检查错误会转成拒绝原因，循环仍能回传一次工具结果。
        return block_tool(tool_name, str(exc))

    if reason is None:
        return None

    # reason 此时是确认提示。只有用户拒绝时，才把这段文字作为拒绝原因返回。
    decision = ask_user(tool_name, args, reason)
    logger.info("[权限] %s 审批结果 %s，原因 %s", tool_name, decision, reason)
    return reason if decision == "deny" else None
