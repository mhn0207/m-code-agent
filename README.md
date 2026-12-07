# m-agent

## 启动

```bash
pip install -r requirements.txt
python main.py
```

每次启动会在项目的 `logs/` 目录创建一个 UTF-8 日志文件，终端会显示文件路径。模型响应、工具调用和工具输出预览会写入该文件，最终回答仍显示在终端。

在 Windows 上，命中拒绝表的命令会直接被阻止。其余 `bash` 调用以及覆盖或编辑已有文件的操作，都会在执行前提示 `是否允许？[y/N]`。输入 `y` 或 `yes` 放行本次调用，直接回车则拒绝。确认结果会写入本次日志。

`read_file` 会拒绝读取 `.env`，文件工具也会拒绝写入项目外的路径。手动批准的 shell 命令仍以当前 Windows 用户的权限执行。命令拒绝表基于文本匹配。

## s04 Hooks

在 `agent/hooks.py` 用 `register_hook(event, callback)` 注册回调。回调按注册顺序调用，遇到第一个非 `None` 的返回值就结束本次分发。

| 事件 | 当前行为 |
|---|---|
| `UserPromptSubmit` | 有效输入发给模型前，记录工作目录。 |
| `PreToolUse` | 每次工具调用前，记录请求并执行 s03 权限检查。返回拒绝原因时跳过工具执行。 |
| `PostToolUse` | 工具返回后，输出超过 100,000 字符时写入警告日志。 |
| `Stop` | 每轮准备结束时，记录活跃历史中的工具结果数。回调可以返回一条非空提示，让模型继续回答。 |

## s05 任务清单

给 Agent 一个多步骤任务时，模型可以先调用 `todo_write` 列出计划，再用 `pending`、`in_progress` 和 `completed` 标记进度。清单显示在终端，只保存在当前进程内存中。

处理同一条用户输入时，连续三个模型回复都没调用 `todo_write`，Agent 会在下一次请求模型前追加 `<reminder>Update your todos.</reminder>`。

## s06 子 Agent

主 Agent 可以用 `task` 委派一个子任务，并在 `description` 里写清目标和必要背景。子 Agent 从这段描述开始，最多请求模型 30 轮，只把最终摘要回传给主 Agent。

子 Agent 和主 Agent 使用同一个工作目录，文件改动会保留。子 Agent 只使用 `bash`、`read_file`、`write_file`、`edit_file` 和 `glob`，工具执行仍走原有权限检查。

## s07 技能

每个技能放在 `skills/<目录名>/SKILL.md`。文件开头用 YAML 定义 `name` 和 `description`，可参考 `skills/code-review/SKILL.md`。添加或修改技能后，重启程序刷新目录。

主 Agent 的系统提示词每次只带技能名称和简介。调用 `load_skill` 时传注册名，例如 `code-review`，完整文件会作为工具结果进入当前对话。技能引用的其他资源可按需使用现有工具访问。

## s08 上下文压缩

主循环先处理超过 200,000 字节的最新一批工具结果，再裁剪超过 50 条的历史中段，最后给旧工具结果换上占位符。大结果保存在 `.task_outputs/tool-results/`，模型可以根据预览里的路径按需读回全文。

历史估算超过 50,000 token 或模型主动调用 `compact` 时，Agent 先把本次会话的原始消息写入 `.transcripts/`，再请求一份摘要继续当前任务。摘要连续失败三次后，本次会话停止再请求摘要。API 报告上下文或请求过大时，本轮最多应急裁剪并重试一次。

## s09 跨会话记忆

在终端输入「记住，排查这个项目时先看 `logs/` 下当前会话的日志」。这一轮正常结束后，Agent 从压缩前的原话提取长期记忆。每条记忆在 `.memory/` 中保存为带 `name`、`description`、`type` 的 YAML 文件头和 Markdown 正文。类型包括 `user`（用户偏好）、`feedback`（工作方式）、`project`（长期项目背景）和 `reference`（资料或入口的位置）。

重新启动后，主 Agent 每轮把 `.memory/MEMORY.md` 的索引放进系统提示词，再让模型根据当前问题选最多 5 条。选择请求失败时按文件名、名称和简介匹配关键词。选中的正文只附在本轮发给模型的消息中。达到 10 条活跃记忆时会尝试整理，移出的旧文件留在 `.memory/archive/`。整个记忆目录都已加入 Git 忽略。

选择和提取复用配置的模型接口，会增加辅助请求。可直接编辑 `.memory/` 顶层的记忆文件，下轮会刷新索引。

## s10 系统提示词组装

主 Agent 的系统提示词由 `agent/prompt.py` 组装。每次请求模型前，`identity` 提供身份和行为要求，`tools` 列出本次实际发送的工具（包括 `compact`），`workspace` 提供工作目录。磁盘上有非空的 `.memory/MEMORY.md` 时，再加入 `memory` 段。选中的记忆正文仍由 s09 附到本轮用户消息。

`get_system_prompt` 用排序后的 JSON 表示运行状态。工具、目录、技能清单或索引内容变化时重新组装，状态相同就复用进程内最近拼好的字符串。每次 API 请求仍携带完整提示词，服务端缓存由模型接口独立处理。

## 配置

在 `.env` 中填写：

| 变量 | 说明 |
|---|---|
| `ANTHROPIC_API_KEY` | API Key |
| `MODEL_ID` | 模型 ID |
| `ANTHROPIC_BASE_URL` | 可选，自建代理地址 |

`.env` 含密钥，已加入 `.gitignore`，不会提交。
