# # 这里是命令行入口，负责接收用户输入、保存对话历史和显示模型回复。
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

from agent.loop import agent_loop


def start_session_log() -> Path:
    # 每次启动用新的文件名，方便回看之前的会话。
    log_dir = Path(__file__).resolve().parent / "logs"
    log_dir.mkdir(exist_ok=True)
    started_at = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    log_path = log_dir / f"agent-{started_at}-{getpid()}.log"

    # agent.loop 里的日志会交给 agent 记录器，再由它写入文件。
    logger = logging.getLogger("agent")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    handler = logging.FileHandler(log_path, encoding="utf-8", errors="backslashreplace")
    handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
    logger.addHandler(handler)
    logger.info("[会话开始]")
    return log_path

# 直接运行 python main.py 时进入交互模式。
if __name__ == "__main__":
    log_path = start_session_log()
    print("Agent Loop")
    print(f"日志文件 {log_path}")
    print("输入问题，回车发送。输入 q 退出。\n")
    # 每次提问都沿用这份列表，模型才能看到前面聊过的内容。
    history = []
    while True:
        try:
            # \033 开头的转义序列让终端把输入提示显示成青色，最后恢复默认颜色。
            query = input("\033[36mm >> \033[0m")
        except (EOFError, KeyboardInterrupt):
            # 输入流结束或用户按 Ctrl+C 时，退出外层循环。
            break
        # strip() 去掉首尾空白，lower() 让大写 Q 也能退出。
        if query.strip().lower() in ("q", "exit", ""):
            break

        # 外层循环每次接收一句用户输入，agent_loop 负责把这一轮处理完。
        history.append({"role": "user", "content": query})
        agent_loop(history)

        # agent_loop 会直接更新 history。[-1] 取最后一条消息，也就是模型这轮的最终回复。
        response_content = history[-1]["content"]
        if isinstance(response_content, list):
            for block in response_content:
                # getattr() 读取内容块的 type，缺少这个属性时返回 None。这里只打印文字块。
                if getattr(block, "type", None) == "text":
                    print(block.text)
        print()
