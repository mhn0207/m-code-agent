# 处理一轮提问。请求模型 → 执行模型要用的工具 → 把结果发回模型 → 拿到最终回答。
import logging

from .config import MODEL, SYSTEM, client
from .hooks import trigger_hooks
from .tools import TOOL_HANDLERS, TOOLS


logger = logging.getLogger(__name__)


def agent_loop(messages: list):
    # messages 就是 main.py 传进来的 history。append() 会直接更新同一份列表。
    # 例如问「有哪些 Python 文件」，模型可能先请求 glob，收到文件列表后才写最终回答。
    rounds_since_todo = 0
    while True:
        # 只有循环准备继续请求模型时才发提醒。上一轮的 tool_result 已经写进历史。
        if rounds_since_todo >= 3 and messages:
            messages.append({"role": "user", "content": "<reminder>Update your todos.</reminder>"})
            rounds_since_todo = 0

        # messages 带着之前的对话和工具结果。tools 告诉模型有哪些工具、各自接受哪些参数。
        # max_tokens 限制本次回复的长度，token 是模型处理文本的单位。
        response = client.messages.create(
            model=MODEL, system=SYSTEM, messages=messages,
            tools=TOOLS, max_tokens=8000,
        )

        # 刚拿到回复时就写入日志，方便回看模型为何停下，以及它返回了哪些内容块。
        logger.info("[模型返回] stop_reason = %s", response.stop_reason)
        logger.info("[模型返回] content = %s", response.content)
        logger.info("[完整响应] %s", response)

        # assistant 代表模型。content 是模型返回的一串内容块，可能同时有文字和工具请求。
        # 先存原始回复，下一次发给模型时，它才能看到工具结果对应哪个请求。
        messages.append({"role": "assistant", "content": response.content})
        # 一个模型回复算一轮，即使里面有多个工具请求也只加 1。
        rounds_since_todo += 1

        # 模型没有要求执行工具时，让 Stop hook 决定是否补一条提示继续请求模型。
        if response.stop_reason != "tool_use":
            follow_up = trigger_hooks("Stop", messages)
            if follow_up:
                # Stop 回调返回提示时，把它当成一条新消息。continue 回到本函数顶部再请求模型。
                messages.append({"role": "user", "content": follow_up})
                continue
            # 默认执行到这里，这一轮结束。main.py 会取出刚存入历史的回复。
            return

        # 模型一次可以请求多个工具。逐个检查回复中的内容块，收集这一批工具的结果。
        results = []
        for block in response.content:
            if block.type == "tool_use":
                # 例如 block.name 是 "glob"，block.input 是 {"pattern": "**/*.py"}。
                # 把整个请求交给执行前的 hook，由权限回调决定能否执行。
                denial_reason = trigger_hooks("PreToolUse", block)
                if denial_reason is None:
                    # 表里存的是函数本身。按名字找到 run_glob，再用 ** 把字典展开成 pattern="**/*.py"。
                    output = TOOL_HANDLERS[block.name](**block.input)
                    if block.name == "todo_write":
                        rounds_since_todo = 0
                    # 工具返回后才触发 PostToolUse。把原请求和输出一起发给回调。
                    trigger_hooks("PostToolUse", block, output)
                else:
                    # 拒绝也是这次工具调用的结果，后面仍用同一个调用 ID 回传。
                    output = f"Permission denied: {denial_reason}"
                # 日志预览前 200 个字符，下面的 content 会保存工具返回的整段文本。
                logger.info("[工具输出预览] %s", output[:200])
                # 用模型给出的调用 ID 标明这份结果对应哪一次工具调用。
                results.append({
                    "type": "tool_result",
                    "tool_use_id": block.id,
                    "content": output,
                })

        # 接口要求以 user 消息承载工具结果，tool_result 标记内容来自工具。
        # 下一次循环会把更新后的历史发给模型，让它根据结果继续回答。
        messages.append({"role": "user", "content": results})
