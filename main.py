# 从这里开始读。输入一句话后，main.py 把它存进 history，再交给 agent_loop 处理。
# agent_loop 结束后，main.py 从同一份 history 取出最后的模型回复并打印。
#
# 下面是以前尝试过的终端输入兼容代码，目前整段是注释。
# try:
#     import readline
#     # 这四行用于处理某些终端输入中文时的退格问题。
#     readline.parse_and_bind('set bind-tty-special-chars off')
#     readline.parse_and_bind('set input-meta on')
#     readline.parse_and_bind('set output-meta on')
#     readline.parse_and_bind('set convert-meta off')
# except ImportError:
#     # 有些环境没有 readline，仍可使用 Python 自带的 input() 读入文字。
#     pass

import logging
from datetime import datetime
from os import getpid
from pathlib import Path

from agent.compact import Compaction
from agent.hooks import trigger_hooks
from agent.loop import agent_loop


def start_session_log() -> Path:
    # __file__ 是当前脚本的路径，parent 是脚本所在的项目目录。
    # exist_ok=True 表示 logs 目录已经存在时可以继续用。
    log_dir = Path(__file__).resolve().parent / "logs"
    log_dir.mkdir(exist_ok=True)
    # 文件名包含启动时间和进程编号，同一台机器上的多次启动可以各自保存日志。
    started_at = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    log_path = log_dir / f"agent-{started_at}-{getpid()}.log"

    # agent.loop、agent.hooks 等子模块的日志会汇总到 agent 这个记录器。
    # INFO 表示从普通运行信息开始记录。propagate=False 让日志到这一层为止。
    logger = logging.getLogger("agent")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    # FileHandler 决定日志写到哪个文件，Formatter 决定每行长什么样。
    handler = logging.FileHandler(log_path, encoding="utf-8", errors="backslashreplace")
    handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
    logger.addHandler(handler)
    logger.info("[会话开始]")
    return log_path

# 直接运行 python main.py 时，Python 把 __name__ 设为 "__main__"，进入交互模式。
if __name__ == "__main__":
    log_path = start_session_log()
    print("Agent Loop")
    print(f"日志文件 {log_path}")
    print("输入问题，回车发送。输入 q 退出。\n")
    # history 是下一次准备交给模型的历史，agent_loop 可以原地缩短它。
    history = []
    # 整个 CLI 会话共用一个 Compaction，原始消息和摘要连续失败次数都在这里累计。
    compaction = Compaction()
    while True:
        try:
            # \033 开头的转义序列让终端把输入提示显示成青色，最后恢复默认颜色。
            query = input("\033[36mm >> \033[0m")
        except (EOFError, KeyboardInterrupt):
            # 输入流结束或用户按 Ctrl+C 时，退出外层循环。
            break
        # 去空白和转小写只用于判断退出。下面存入历史时仍使用原始输入。
        if query.strip().lower() in ("q", "exit", ""):
            break

        # 先触发提交事件，再把原始输入同时记入 history 和 compaction.transcript。
        trigger_hooks("UserPromptSubmit", query)
        compaction.record(history, {"role": "user", "content": query})
        # main.py 的循环负责接收下一句，agent_loop 的循环负责处理这一句。
        agent_loop(history, compaction)

        # agent_loop 会直接更新 history。[-1] 取最后一条消息，也就是模型这轮的最终回复。
        response_content = history[-1]["content"]
        if isinstance(response_content, list):
            for block in response_content:
                # getattr() 读取内容块的 type，缺少这个属性时返回 None。这里只打印文字块。
                if getattr(block, "type", None) == "text":
                    print(block.text)
        print()
