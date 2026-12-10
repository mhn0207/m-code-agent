# m-agent

m-agent 是一个用 Python 编写的终端编程 Agent。它可以在当前项目里查阅和修改文件、运行命令、维护跨会话任务，并把子任务交给队友处理。主 Agent（Lead）通过支持 Anthropic Messages 接口的模型发起工具调用。本地运行层负责工具分派、权限确认、上下文管理、调度和协作。

项目适合需要多轮推进的代码工作，例如排查一个问题后继续修复和验证，或者把带依赖的工作拆给多个队友，并让它们在各自的 Git 工作目录中执行。

## 快速开始

需要 Python 3.10 或更新版本，以及一个支持 Anthropic Messages 接口的模型。使用 worktree 功能时，需要本机安装 Git，并从已有提交的 Git 仓库启动。

获取源码后，从仓库根目录安装依赖。

```powershell
git clone https://github.com/mhn0207/m-code-agent.git
cd m-code-agent
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

在仓库根目录创建 `.env`，填写实际密钥和模型 ID。

```dotenv
ANTHROPIC_API_KEY=your-api-key
MODEL_ID=your-model-id
```

如果使用兼容网关，可在同一文件设置 `ANTHROPIC_BASE_URL`。如需在模型持续过载时切换到同一地址下的备用模型，可加上 `FALLBACK_MODEL_ID`。`.env` 已加入 Git 忽略。

启动 CLI。macOS 或 Linux 上，虚拟环境解释器的路径是 `.venv/bin/python`。

```powershell
.\.venv\Scripts\python.exe main.py
```

终端显示 `m >>` 后可以直接输入任务，输入 `q` 退出。每次启动会显示本次会话的日志路径。

| 目标 | 可以输入的任务 |
| --- | --- |
| 读代码 | 找出项目的 CLI 入口和工具分派入口，说明一次调用如何走完。 |
| 运行检查 | 运行项目现有测试，汇总失败项和对应文件。 |
| 跨会话工作 | 保存两个任务，先排查接口，再根据排查结果补测试。 |
| 并行协作 | 创建两个独立的任务和 worktree，请队友分别检查配置和测试。 |
| 定时检查 | 在每个工作日上午 9 点运行 `git status`，保存这个计划。 |
| 尝试 MCP | 连接 `docs`，找与 worktree 相关的样例文档。 |

### 复现队友在 worktree 中修复代码

完成上面的依赖安装和模型配置后，在 m-agent 根目录运行演示。脚本用真实模型启动一名队友，只允许它在演示任务中运行指定测试并修改示例文件。

```powershell
.\.venv\Scripts\python.exe -B examples/team_worktree_demo.py
```

每次运行都会创建独立的临时 Git 仓库。看到 `Verified:` 就表示脚本核对了认领记录、worktree 中先失败后通过的测试、队友汇报和主工作区状态。终端最后输出的 `report.json` 路径包含核验结果、worktree 路径和代码差异。

## 核心能力

| 能力 | 本项目的实现 |
| --- | --- |
| 本地工具与权限 | 主 Agent 可以运行 shell 命令、读写和编辑文本文件，并按模式查找文件。工具先检查当前角色的配置，再经过权限检查。 |
| 执行回调 | `UserPromptSubmit`、`PreToolUse`、`PostToolUse` 和 `Stop` 提供生命周期扩展点。内置回调记录输入所处的工作目录、工具请求、长输出和工具结果计数。 |
| 计划与任务 | `todo_write` 跟踪当前会话的计划。持久任务板记录依赖、负责人和进度，只有依赖全部完成的待办任务才能被认领。 |
| 技能与记忆 | 从 `skills/<目录>/SKILL.md` 读取技能目录，用 `load_skill` 按需加载全文。记忆以 Markdown 保存，系统提示词带索引，选中的正文附到当前请求。 |
| 压缩与恢复 | 大工具结果落盘，历史中段和旧结果按预算裁剪。必要时生成摘要。主模型请求支持 429／529 重试、配置备用模型、输出截断后的续写，以及上下文超长后的应急压缩。 |
| 后台执行与调度 | 后台 shell 命令先返回任务编号，完成后把通知送回 Agent。Cron 按本地时间触发，CLI 空闲时处理，忙时排队。默认可保存计划并在重启后继续调度。 |
| 子 Agent 与团队 | `task` 同步委派一次子任务，使用独立的消息历史并返回最终摘要。`spawn_teammate` 启动队友线程，支持邮箱通信、计划审批、关闭请求和自主认领。 |
| Git worktree 隔离 | 可以为任务绑定独立目录和分支。队友认领后，shell、读取和写入操作使用对应目录，执行前沿用原有权限规则。 |
| MCP 工具适配 | 内置的进程内模拟服务 `docs` 提供样例文档搜索和删除。连接后，发现的工具会以 `mcp__<server>__<tool>` 命名并加入下一次模型请求。 |

## 一轮请求如何运行

`main.py` 将普通输入和到期的定时提示交给同一个主循环。主循环依据响应中实际出现的 `tool_use` 内容块来继续工具轮，并按调用 ID 返回 `tool_result`。输出截断等情况由独立的恢复逻辑处理。

```mermaid
flowchart TD
    A["终端输入或到期的定时提示"] --> B["UserPromptSubmit 及本轮记忆选择"]
    B --> C["收取后台结果和队友来信"]
    C --> D["压缩已有历史并追加新通知"]
    D --> E["组装工具池及系统提示词"]
    E --> F["请求模型并处理重试和恢复"]
    F --> G{"响应含 tool_use？"}
    G -->|有| H{"工具已启用且通过权限检查？"}
    H -->|通过| I["分派内置工具、MCP 或后台命令"]
    H -->|拒绝| J["回传本批工具结果"]
    I --> P["同步结果触发 PostToolUse，后台命令先返回编号"]
    P --> J
    J --> C
    G -->|无| K["执行 Stop 回调"]
    K -->|有追加提示| C
    K -->|结束本轮| L["返回终端，普通回合按需更新记忆"]
```

默认启用全部功能时，CLI 给主 Agent 提供 27 个内置工具，包含 `connect_mcp`。每次请求都会根据角色配置、会话组件和 MCP 连接状态生成工具清单。同步工具执行后运行 `PostToolUse`，后台工具在主循环收取完成结果时运行该回调。

前台和队友的 Bash 工具会在输出前报告退出码或超时。后台 Bash 先返回任务编号，结束后再发送 `task_notification`，其中的 `status` 表示成功（`succeeded`）、失败（`failed`）或超时（`timed_out`）。即使命令没有输出或输出被截短，模型也能看到执行结果。

## 配置

[config.yaml](config.yaml) 收录运行默认值，包括模型预算、重试、压缩、记忆、超时、日志、数据路径和功能开关。程序在启动时加载配置。修改后重新启动生效。

| 配置项 | 用途 |
| --- | --- |
| `model`、`recovery` | 模型 ID、备用模型、输出预算和恢复参数。`MODEL_ID`、`FALLBACK_MODEL_ID`、`ANTHROPIC_BASE_URL` 的环境值优先，`.env` 中的同名设置会覆盖继承的环境值。 |
| `features` | 启停后台执行、压缩、记忆、调度、团队、技能、待办、任务板、worktree 和 MCP。关闭任务板会同时停用 worktree 管理和队友任务板认领。 |
| `tools` | 用 `main_disabled`、`subagent_disabled` 和 `teammate_disabled` 关闭相应角色的内置工具。运行层也会拒绝这些工具的调用。 |
| `hooks.enabled` | 选择内置日志回调。设为 `[]` 可以关闭日志回调，工具权限检查始终生效。 |
| `mcp.enabled_servers` | 选择允许连接的内置服务。设为 `[]` 会移除 `connect_mcp`。 |
| `paths`、`prompts` | 配置数据路径和主 Agent、子 Agent 的身份模板。工具、技能、记忆和 MCP 状态由运行时注入。 |

可以直接修改 `config.yaml`，也可以把个人设置写入被 Git 忽略的 `config.local.yaml`，只填写需要覆盖的字段。映射按字段合并，列表整项替换。

```yaml
features:
  scheduler: false
tools:
  teammate_disabled: [write_file]
```

```powershell
$env:M_AGENT_CONFIG = 'config.local.yaml'
.\.venv\Scripts\python.exe main.py
```

## 权限与本地数据

终端的 `是否允许？[y/N]` 接受 `y` 或 `yes`，直接回车会拒绝。默认需要确认的操作包括 shell 命令、修改已有文件、丢弃 worktree 改动，以及 MCP 中标记为破坏性的工具。危险命令会先经拒绝规则检查。文件工具限制在当前工作区，`read_file` 会阻止读取 `.env`。获准的 shell 命令以当前操作系统用户权限运行。Git worktree 隔离的是项目文件目录。

| 默认位置 | 内容 |
| --- | --- |
| `logs/` | 每次启动的本地日志，包括模型响应、工具调用和结果预览。日志目录相对于项目代码目录。 |
| `.memory/` | 跨会话记忆、`MEMORY.md` 索引及整理归档。 |
| `.tasks/` | 持久任务、依赖、认领状态和 worktree 绑定。 |
| `.scheduled_tasks.json` | 已保存的定时计划。CLI 运行期间调度，关闭期间错过的触发时间不会补跑。 |
| `.mailboxes/`、`.worktrees/` | 会话内队友邮箱，以及与 Git 分支关联的隔离目录。队友在线状态随 CLI 会话结束。 |
| `.transcripts/`、`.task_outputs/tool-results/` | 压缩前的对话归档及超预算的完整工具输出。 |

除日志外，表中的路径相对于启动 CLI 的工作目录。修改数据路径时可继续指定旧位置，或把要保留的数据迁到新位置。已有 worktree 的目录还记录在 Git 中。

## 源码导航与验证

| 入口 | 职责 |
| --- | --- |
| [main.py](main.py)、[agent/loop.py](agent/loop.py) | CLI 会话、调度交付、主循环及工具结果回传。 |
| [agent/settings.py](agent/settings.py)、[agent/config.py](agent/config.py) | YAML 加载与校验、环境配置、模型客户端。 |
| [agent/tools/](agent/tools/)、[agent/hooks.py](agent/hooks.py)、[agent/permissions.py](agent/permissions.py) | 内置工具、执行回调和权限判断。 |
| [agent/prompt.py](agent/prompt.py)、[agent/memory.py](agent/memory.py)、[agent/compact.py](agent/compact.py)、[agent/recovery.py](agent/recovery.py) | 提示词、持久记忆、上下文裁剪和请求恢复。 |
| [agent/background.py](agent/background.py)、[agent/cron.py](agent/cron.py) | 后台命令队列和定时调度。 |
| [agent/team.py](agent/team.py)、[agent/team_protocols.py](agent/team_protocols.py)、[agent/worktrees.py](agent/worktrees.py)、[agent/mcp.py](agent/mcp.py) | 团队协作、协议、工作目录隔离和 MCP 工具发现。 |

在已安装依赖的 Python 环境中运行以下检查。测试使用模拟模型响应，可以离线执行。

```powershell
python -m compileall -q main.py agent tests
python -m unittest discover -s tests -v
```

## 参考与许可

运行架构参考 [Learn Claude Code 的综合 Agent 回合](https://learn.shareai.run/zh/s20/)。本仓库按 [MIT License](LICENSE) 发布。
