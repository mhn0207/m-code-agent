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

## s11 主 Agent 请求错误恢复

| 情况 | 本轮如何继续 |
|---|---|
| 输出达到 `max_tokens` | 第一次用相同历史把上限从 8,000 提到 64,000 并重发。再次截断时，保留已经生成的可见文本，最多续写 3 次。模型明确拒绝 64,000 输出上限时，用原来的 8,000 上限续写。 |
| 上下文超长 | 复用 s08 应急压缩，缩短历史后重试一次。仍然过长则结束本轮。 |
| 429 限流或 529 过载 | 每次主请求最多额外重试 10 次。有有效的 `Retry-After` 时按其等待，否则从 0.5 秒开始指数退避，加上随机抖动。连续 3 次 529 且配置了备用模型时，本轮后续请求使用备用模型。 |

64,000 上限的请求通过 SDK 的流式接口收集完整回复，终端会在本轮结束后一起显示续写片段。恢复耗尽时，终端会显示本轮结束原因，并继续等待下一条输入。重试细节记在本次会话日志。

## s12 跨会话任务

可以在终端输入「把建数据库表、写 API、写测试存成跨会话任务。API 等表建好，测试等 API 写完」。主 Agent 先用 `create_task` 建上游任务，再把返回的 ID 放进下游任务的 `blockedBy`。每个任务保存到项目内的 `.tasks/<id>.json`，该目录已加入 Git 忽略。

`claim_task` 只认领依赖已全部完成的 `pending` 任务，写入负责人并把状态改为 `in_progress`。依赖缺失时也会阻止认领。`complete_task` 把进行中的任务改为 `completed`，并报告因此刚解锁的下游。实现按 `blockedBy` 检查依赖，省略环检测和取消认领。

重启后，可以输入「列出已保存的任务，继续上次的工作」。`list_tasks` 返回摘要，`get_task` 返回完整描述、负责人和依赖。`todo_write` 仍可用来跟踪本轮的步骤。

## s13 后台命令

可以输入「用 `bash` 在后台跑构建，等它的时候读构建配置」。主 Agent 的 `bash` 接收 `run_in_background`。`true` 启动后台命令，`false` 等待命令结束。省略时，Agent 根据 `install`、`build`、`pytest` 等关键词判断。命令仍需通过原有权限检查和终端确认。

后台命令启动后立即返回 `bg_0001` 这类编号。命令结束后，下一次请求模型时会附上 `<task_notification>`，包含编号、命令和最多 200 个字符的输出预览。CLI 正在等输入时，通知会随下一条问题送出。同步命令最多等 120 秒，后台命令最多等 900 秒。后台命令从空输入读取，结果只留在当前会话。退出 CLI 时可能仍有子进程在运行。

## s14 定时任务

可以输入「每个工作日上午 9 点用 `git status` 检查工作区，保存这个计划」，或提供表达式 `0 9 * * 1-5`。`schedule_cron` 接收本地时间的五段表达式，字段依次是分钟、小时、日、月、星期，支持 `*`、`*/N`、数字、范围和逗号分隔的列表。`list_crons` 查看计划和等待中的任务，`cancel_cron` 按编号取消。

调度线程每秒检查一次，同一计划每分钟最多入队一次。CLI 空闲时自动开启一轮处理，忙时先排队。`recurring=false` 触发一次后移除。默认保存到 `.scheduled_tasks.json`，重新启动会恢复计划。同一工作区只有一个 CLI 负责持久任务，设 `durable=false` 可创建当前会话内的计划。CLI 关闭期间停止调度，错过的时间点和退出时尚未处理的队列不会补跑。

定时回合仍遵守终端确认规则。如果提示「请先按 Enter 结束当前输入」，先结束普通输入，再按新的 `是否允许？[y/N]` 提示回答。已经输入的普通问题会留待本轮结束后处理。

## s15 Agent 团队

可以输入「组队检查代码。让 `coder` 看接口实现，`reviewer` 看测试覆盖，把发现发给 Lead」。Lead 用 `spawn_teammate` 分配任务。每个队友在独立线程里使用自己的对话历史，每轮工作最多请求模型 10 次，结束时向 Lead 发送汇报。原来的 `task` 仍可用来同步委派一次性任务。

Lead 和队友用 `send_message` 互发消息。收件箱是 `.mailboxes/<会话编号>/<名字>.jsonl`，读取后会清空。Lead 可用 `check_inbox` 主动查看，也会在后续模型请求前自动收到新消息。CLI 退出后团队结束。

队友可调用 `bash`、`read_file`、`write_file` 和 `send_message`。队友的 `bash` 和写文件请求先交给 Lead 走原有权限检查，有确认提示时仍按终端里的 `是否允许？[y/N]` 操作。队友获准后运行的命令从空输入读取，终端仍可处理其他输入。

## s16 团队协议

可以输入「让 `coder` 列出改动计划，等我看过再让它继续」。Lead 用 `request_plan` 分工，队友用 `submit_plan` 提交计划，Lead 按返回的 `request_id` 调用 `review_plan` 同意或拒绝，并可附反馈。计划审批记录的是协作决定，`bash` 和写文件仍由原有权限规则检查。

Lead 可以用 `request_shutdown` 让队友在当前工具调用结束后退出。队友回传包含相同 `request_id` 的 `shutdown_response`，Lead 在读取收件箱时将有效回复更新为 `approved` 或 `rejected`。重复回复、类型不符或收发方向不符的回复不会改写状态。

## s17 队友自主认领

可以让 Lead 用 `create_task` 准备任务，再启动队友去处理任务板。队友完成一轮后每 5 秒先检查收件箱，再找 `pending`、没有负责人且依赖已完成的任务。收到新消息或成功认领后继续工作，待命 60 秒无新工作就退出。计划等审批时暂停自动认领，关机请求在工作和待命阶段都有效。

队友可用 `list_tasks` 查看任务板，用 `claim_task` 以自己的名字认领，再用 `complete_task` 完成自己负责的任务。手动和自动认领共用原有的文件锁。队友的汇报和有效协议回复会进入 Lead 的对话。

## s18 任务目录隔离

Lead 可以先创建任务，再用 `create_worktree(name, task_id)` 从当前 Git `HEAD` 建立 `.worktrees/<name>/` 和分支 `wt/<name>`。任务保持 `pending`。队友认领后，`bash`、`read_file` 和 `write_file` 从对应目录运行，原有的权限检查照常执行。队友完成当前任务后才认领下一张卡片，未绑定目录的任务使用主工作区。

`keep_worktree(name)` 保留目录和分支供审阅。任务完成后，`remove_worktree(name)` 可以清理目录及分支，并解除任务绑定。目录有文件改动或分支有当前 `HEAD` 未包含的提交时，删除需要传入 `discard_changes=true` 并在终端确认。生命周期记录保存在 `.worktrees/events.jsonl`。

## s19 MCP 模拟工具

可以输入「连接 `docs`，搜索和 worktree 有关的示例」。Lead 用 `connect_mcp(name="docs")` 发现工具。下一次模型请求就能调用 `mcp__docs__search(query="worktree")`。连接保留到 CLI 退出，组队模式下也由 Lead 调用。系统提示词会随已连接服务和工具清单更新。

`docs` 是进程内的模拟服务，数据来自内置的示例文档。`mcp__docs__delete_document(document_id)` 会在终端请求确认，获准后只删除当前会话的样例数据。

## s20 完整的一轮

`main.py` 接收终端输入或调度队列里的提示词。两条路径都会触发 `UserPromptSubmit`，再进入 `agent/loop.py` 的同一个主循环。

1. 收取后台任务结果和队友来信，先裁剪已有历史，再把刚到的通知附到请求中。系统提示词列出当前工具、技能、记忆索引和已连接的 MCP 服务。
2. 请求模型。遇到限流、过载、截断或上下文过长时，沿用 s08 和 s11 的重试、续写和压缩。
3. 按回复里的 `tool_use` 块调用工具。允许执行的请求经过原有权限检查，结果带原 ID 回传。后台命令先返回启动编号，完成后才发结果通知。
4. 模型没有发出工具调用时，`Stop` 可以返回追加提示，否则该轮结束。压缩前的原始对话和工具结果仍由会话的 `Compaction.transcript` 保存。

## 配置

项目根目录的 [config.yaml](config.yaml) 收录运行默认值、数据路径和功能开关。修改后重新启动 CLI。命令的确认规则、危险命令拒绝规则和工作目录边界仍由代码执行。

保留现有 `.env` 即可继续运行。

| 变量 | 说明 |
|---|---|
| `ANTHROPIC_API_KEY` | API Key |
| `MODEL_ID` | 模型 ID |
| `ANTHROPIC_BASE_URL` | 可选，自建代理地址 |
| `FALLBACK_MODEL_ID` | 可选，在同一 API 地址可用的备用模型 ID |

`.env` 含密钥，已加入 `.gitignore`。同名环境变量继续由 `.env` 优先覆盖，最终环境变量优先于 YAML 的 `model.id`、`model.base_url` 和 `model.fallback_id`。

可以直接编辑 `config.yaml`，也可以在仓库根目录创建 Git 忽略的 `config.local.yaml`，只填写要覆盖的字段。例如，让 `bash` 保持同步执行，关闭定时调度，并禁止队友写文件。

```yaml
features:
  background: false
  scheduler: false
tools:
  teammate_disabled: [write_file]
```

PowerShell 启动时用环境变量选择覆盖文件。相对路径从当前目录解析，合并时列表整项替换。

```powershell
$env:M_AGENT_CONFIG = 'config.local.yaml'
python main.py
```

- `features` 控制功能及其工具。关闭后台执行后，`bash` 默认同步执行，明确要求后台执行的调用会收到错误。关闭压缩会跳过预处理、摘要和上下文超长时的补救压缩。
- `tools.*_disabled` 按角色关闭内置工具。关闭的工具会从请求和提示词里移除，模型仍发出同名调用时会收到工具不可用的结果。
- `hooks.enabled` 选择日志回调。填写 `[]` 可停用这些回调，工具权限确认仍会执行。
- `mcp.enabled_servers` 选择可连接的内置服务。当前只有模拟服务 `docs`，填写 `[]` 会移除 `connect_mcp`。
- `features.tasks: false` 同时停用 worktree 管理和队友任务板认领。单独关闭 worktree 时，队友会跳过已绑定 worktree 的任务。关闭记忆或调度会停止访问相应数据，重新开启后可继续使用原数据。
- `paths.logs` 相对于代码目录，其余数据路径相对于 CLI 的启动目录。默认路径和文件格式沿用现有定义。自定义路径时，要继续使用旧数据，可选择原位置或先把相关数据迁到新位置。已有 worktree 的路径还记录在 Git 中。
- `prompts` 指向代码目录内的主 Agent 和子 Agent 身份模板。子 Agent 模板支持 `{workspace}`，工具、技能、记忆和 MCP 的当前状态仍由代码拼入主 Agent 的提示词。
