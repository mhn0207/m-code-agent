# 从这里开始读。输入一句话后，main.py 把它存进 history，再交给 agent_loop 处理。
# agent_loop 返回本轮要显示的文本，可能由几个续写片段组成。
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
from contextlib import nullcontext
from datetime import datetime
from os import getpid
from pathlib import Path
from queue import Empty
from uuid import uuid4

from agent.background import BackgroundTasks
from agent.compact import Compaction
from agent.console import EXIT_WORDS, ConsoleInput
from agent.cron import CronScheduler
from agent.hooks import trigger_hooks
from agent.loop import MCP_ENABLED, agent_loop
from agent.mcp import MCPRegistry
from agent.permissions import confirmation_input
from agent.settings import FEATURES, PROJECT_DIR, SETTINGS
from agent.team import AgentTeam
from agent.tools.files import WORKDIR


def start_session_log() -> Path:
    # 日志目录相对于项目代码目录。已存在的目录可以继续使用。
    log_dir = PROJECT_DIR / SETTINGS["paths"]["logs"]
    log_dir.mkdir(parents=True, exist_ok=True)
    # 文件名包含启动时间和进程编号，同一台机器上的多次启动可以各自保存日志。
    started_at = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    log_path = log_dir / f"agent-{started_at}-{getpid()}.log"

    # agent.loop、agent.hooks 等子模块的日志会汇总到 agent 这个记录器。
    # propagate=False 让日志到这一层为止。
    logger = logging.getLogger("agent")
    logger.setLevel(SETTINGS["logging"]["level"])
    logger.propagate = False
    # FileHandler 决定日志写到哪个文件，Formatter 决定每行长什么样。
    handler = logging.FileHandler(log_path, encoding="utf-8", errors="backslashreplace")
    handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
    logger.addHandler(handler)
    logger.info("[会话开始]")
    return log_path


def run_session(scheduler: CronScheduler | None, console: ConsoleInput, team: AgentTeam | None) -> None:
    # history 是下一次准备交给模型的历史，agent_loop 可以原地缩短它。
    history = []
    # 整个 CLI 会话共用一个 Compaction，原始消息和摘要连续失败次数都在这里累计。
    compaction = Compaction()
    # 下一条用户输入也能收到同一会话里的后台完成通知。
    background = BackgroundTasks() if FEATURES["background"] else None
    mcp = MCPRegistry() if MCP_ENABLED else None
    while True:
        try:
            query = console.read_query(timeout=SETTINGS["cli"]["poll_seconds"])
        except Empty:
            if team is not None and team.service_next_tool_request():
                continue
            if scheduler is None or not scheduler.has_due_job():
                continue
            # 手动和定时回合都在主线程执行。Agent 忙时，调度器继续排队，等它空闲再交付。
            print("\n[定时任务] 开始处理。", flush=True)
            answer = agent_loop(
                history, compaction, background=background, scheduler=scheduler, scheduled=True, team=team, mcp=mcp,
            )
        else:
            if query is None or query.strip().lower() in EXIT_WORDS:
                break
            trigger_hooks("UserPromptSubmit", query)
            compaction.record(history, {"role": "user", "content": query})
            answer = agent_loop(history, compaction, background=background, scheduler=scheduler, team=team, mcp=mcp)

        if answer:
            print(answer)
        print()


def main() -> None:
    log_path = start_session_log()
    print("Agent Loop")
    print(f"日志文件 {log_path}")
    print("输入问题，回车发送。输入 q 退出。\n")
    scheduler = CronScheduler(WORKDIR / SETTINGS["paths"]["scheduled_tasks"]) if FEATURES["scheduler"] else None
    console = ConsoleInput()
    # 每个 CLI 会话用不同的邮箱目录，另一终端的 Lead 不会消费这组队友的消息。
    team = AgentTeam(WORKDIR / SETTINGS["paths"]["mailboxes"] / uuid4().hex) if FEATURES["team"] else None
    token = confirmation_input.set(console.confirm)
    try:
        with scheduler.running() if scheduler is not None else nullcontext():
            if scheduler is not None and scheduler.durable_error:
                print(f"持久定时任务暂不可用：{scheduler.durable_error}")
            run_session(scheduler, console, team)
    except KeyboardInterrupt:
        pass
    finally:
        if team is not None:
            team.close()
        confirmation_input.reset(token)


if __name__ == "__main__":
    main()
