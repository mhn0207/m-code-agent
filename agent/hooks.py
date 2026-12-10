# Hook 是在指定时机自动运行的函数。主流程喊出事件名，例如 "PreToolUse"，
# 这里就从注册表找出挂在这个事件下的函数，按顺序调用。
import logging
from collections.abc import Callable

from .permissions import check_permission, confirmation_reason
from .settings import SETTINGS, validate_names
from .tools.files import WORKDIR


logger = logging.getLogger(__name__)

# 字典的键是事件名，值是函数列表。Callable 表示可调用的函数，str | None 表示返回字符串或 None。
# 四个事件依次对应提交问题、执行工具前、执行工具后、准备结束一轮问答。
HOOKS: dict[str, list[Callable[..., str | None]]] = {
    "UserPromptSubmit": [],
    "PreToolUse": [],
    "PostToolUse": [],
    "Stop": [],
}


def register_hook(event: str, callback: Callable[..., str | None]) -> None:
    # callback 就是等事件发生时再调用的函数。append 会把它排在已有函数之后。
    HOOKS[event].append(callback)


def trigger_hooks(event: str, *args) -> str | None:
    # *args 收集事件携带的位置参数。例如 PostToolUse 携带工具请求 block 和输出 output。
    for callback in HOOKS[event]:
        result = callback(*args)
        # None 表示交给下一个回调处理。拿到返回值后立即交给触发事件的那段代码。
        # PreToolUse 用返回值表示拒绝，Stop 可以用非空字符串发起续跑。
        if result is not None:
            return result
    return None


def pre_tool_use(block, *, reason: str | None = None) -> str | None:
    # 动态工具的确认原因来自本次工具池，沿用已有的权限 hook 和终端确认。
    token = confirmation_reason.set(reason)
    try:
        return trigger_hooks("PreToolUse", block)
    finally:
        confirmation_reason.reset(token)


def prompt_log_hook(_query: str) -> None:
    # _query 中是用户原始输入，当前回调只需要工作目录。前导下划线表示这个参数没有用到。
    logger.info("[HOOK] UserPromptSubmit 工作目录 %s", WORKDIR)


def tool_log_hook(block) -> None:
    logger.info("[工具调用] %s 参数=%s", block.name, block.input)


def permission_hook(block) -> str | None:
    # 从模型的工具请求对象取出工具名和参数，再交给 permissions.py 中原有的规则。
    return check_permission(block.name, block.input)


def large_output_hook(block, output: str) -> None:
    # len() 计算输出字符串的字符数。这个回调只记录警告，后面仍会按原样回传输出。
    threshold = SETTINGS["logging"]["large_output_warning_chars"]
    if len(output) > threshold:
        logger.warning("[HOOK] PostToolUse %s 输出超过 %s 字符", block.name, f"{threshold:,}")


def summary_hook(messages: list) -> None:
    # messages 是从本次启动到现在的完整对话历史，所以每轮结束都会得到累计数量。
    tool_count = 0
    for message in messages:
        content = message.get("content")
        # 用户的普通问题通常是字符串。只有列表里的 tool_result 字典才计数，拒绝结果也算一个。
        if isinstance(content, list):
            # 每个符合条件的块会产生一个 True，sum 把 True 按 1 加起来。
            tool_count += sum(
                isinstance(block, dict) and block.get("type") == "tool_result"
                for block in content
            )
    logger.info("[HOOK] Stop 本次会话累计收到 %d 个工具结果", tool_count)


# 保持执行顺序。权限检查固定注册，日志回调按配置选择。
_BUILTIN_HOOKS = (
    ("UserPromptSubmit", prompt_log_hook),
    ("PreToolUse", tool_log_hook),
    ("PreToolUse", permission_hook),
    ("PostToolUse", large_output_hook),
    ("Stop", summary_hook),
)
_enabled_hooks = SETTINGS["hooks"]["enabled"]
validate_names("hooks.enabled", _enabled_hooks, (callback.__name__ for _, callback in _BUILTIN_HOOKS
                                               if callback is not permission_hook))
for _event, _callback in _BUILTIN_HOOKS:
    if _callback is permission_hook or _callback.__name__ in _enabled_hooks:
        register_hook(_event, _callback)
