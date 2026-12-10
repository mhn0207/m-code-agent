# Repository Guidelines

## 项目结构

m-agent 是通过 Anthropic Messages 接口工作的 Python 终端编程 Agent。[README.md](README.md) 面向使用者，说明启动、配置、运行架构和默认能力。

- `main.py` 管理 CLI 会话、输入和定时任务交付。`agent/loop.py` 管理主模型请求、工具池、权限入口、工具结果和通知回传。
- `config.yaml` 提供运行默认值。`agent/settings.py` 负责加载、覆盖和校验，`agent/config.py` 负责读取 `.env` 并初始化模型客户端。
- `agent/tools/` 包含工具参数定义、注册和处理函数。`agent/hooks.py` 提供生命周期回调，`agent/permissions.py` 管理工具确认和限制。
- `agent/prompt.py`、`agent/memory.py`、`agent/compact.py` 和 `agent/recovery.py` 管理提示词、记忆、历史和请求恢复。`prompts/` 存放身份模板，`skills/` 存放可加载的技能。
- `agent/background.py`、`agent/cron.py`、`agent/team.py`、`agent/team_protocols.py`、`agent/worktrees.py` 和 `agent/mcp.py` 分别负责后台命令、调度、团队、协议、目录隔离和 MCP 工具适配。当前内置的 MCP 服务是进程内模拟服务 `docs`。
- `tests/` 使用标准库 `unittest`，覆盖上下文裁剪、配置校验、工具开关及已有数据兼容。

## 本地开发

从仓库根目录使用 Python 3.10 或更新版本。worktree 操作还需要 Git。

```powershell
python -m pip install -r requirements.txt
python -m compileall -q main.py agent tests
python -m unittest discover -s tests -v
```

用已有 `.env` 运行 `python main.py`，看到 `m >>` 后输入 `q` 验证启动和退出。`ANTHROPIC_API_KEY` 和 `MODEL_ID` 是常用设置，自定义接口使用 `ANTHROPIC_BASE_URL`。本地覆盖用 `M_AGENT_CONFIG` 指向 YAML 文件，可使用被 Git 忽略的 `config.local.yaml`。提交时只纳入需要共享的默认配置和源文件。密钥、终端日志、对话归档、任务板和其他会话数据保留在本地。

## 修改约定

- 使用四空格缩进。模块、函数和变量使用 `snake_case`，模块级常量使用 `UPPER_CASE`。
- 增加可调参数时，同步更新 `config.yaml` 的默认值、`agent/settings.py` 的校验以及实际使用该参数的入口。默认行为和现有数据格式应保持兼容。数据路径或存储格式有变动时，说明旧数据如何继续使用。
- 增加或修改工具时，同步核对名称、参数定义、处理函数及各角色的工具池。工具的可用性检查须覆盖模型请求和实际分派，包括 `compact`、后台 `bash` 等专用路径。工具结果要保留对应的调用 ID。
- 工具权限统一接入 `PreToolUse`。配置可关闭日志回调，权限检查固定生效。检查队友文件操作及 shell 调用时，使用该队友实际绑定的工作目录。
- 涉及记忆、任务板、定时计划、队友邮箱或 worktree 的改动，检查读取已有记录和进程间锁定的行为。涉及工具批次、压缩或通知时，保持工具调用和结果配对。
- 行为、命令或配置方式有变化时，更新 `README.md`。优先运行与改动相关的现有测试，必要时补针对性回归测试。用模拟模型响应、子进程或隔离工作区验证，让测试可以在无 API 密钥的情况下运行。

## 提交与拉取请求

提交标题使用简洁的英文动词短语，例如 `Handle empty tool output`。提交和拉取请求说明应写明用户可见变化、验证结果及相关议题。按用户授权执行推送或部署。
