import logging

from .config import MODEL, SYSTEM, client
from .permissions import check_permission
from .tools import TOOL_HANDLERS, TOOLS


logger = logging.getLogger(__name__)


def agent_loop(messages: list):
    # messages 就是 main.py 传进来的 history。append() 会直接更新同一份列表。
    # 内层循环处理一轮用户提问。一次提问可能需要请求模型好几次。
    while True:
        # 把对话历史和工具说明发给模型。max_tokens 用 token（模型处理文本的单位）限制这次回复的长度。
        response = client.messages.create(
            model=MODEL, system=SYSTEM, messages=messages,
            tools=TOOLS, max_tokens=8000,
        )

        # 刚拿到回复时就写入日志，方便回看模型为何停下，以及它返回了哪些内容块。
        logger.info("[模型返回] stop_reason = %s", response.stop_reason)
        logger.info("[模型返回] content = %s", response.content)
        logger.info("[完整响应] %s", response)

        # 先保存完整的模型回复。assistant 代表模型，回复里可能包含文字和工具调用。
        messages.append({"role": "assistant", "content": response.content})

        # stop_reason 表示模型为何停下。只有 tool_use 才需要执行工具并继续问模型。
        if response.stop_reason != "tool_use":
            return

        # 模型一次可以请求多个工具。逐个检查回复中的内容块，收集这一批工具的结果。
        results = []
        for block in response.content:
            if block.type == "tool_use":
                # 不同工具的参数不同，按原样记录模型传来的工具名和参数。
                logger.info("[工具调用] %s 参数=%s", block.name, block.input)
                denial_reason = check_permission(block.name, block.input)
                if denial_reason is None:
                    # ** 会把参数字典展开成命名参数，例如 run_bash(command="git status")。
                    output = TOOL_HANDLERS[block.name](**block.input)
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
