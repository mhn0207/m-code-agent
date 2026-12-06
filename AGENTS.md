# Repository Guidelines

## 项目结构

- `main.py` 是交互式命令行入口，负责维护对话历史并打印模型的最终回复。
- `agent/config.py` 加载本地配置并初始化 Anthropic 客户端。`agent/loop.py` 负责发送消息、分派工具调用，并将工具结果送回模型。
- `agent/tools/` 存放工具的参数定义和处理函数。`agent/tools/__init__.py` 负责注册工具，`agent/tools/bash.py` 实现命令执行工具。
- `requirements.txt` 列出运行依赖，`README.md` 提供启动说明。仓库目前没有测试目录或资源目录。

## 本地配置与开发

在仓库根目录使用 Python 环境执行以下命令。

- `python -m pip install -r requirements.txt` 安装 Anthropic SDK 和 `python-dotenv`。
- `python main.py` 直接从源码启动命令行程序。输入 `q` 退出。
- `python -m compileall -q main.py agent` 检查 Python 源码能否编译。

在已被 Git 忽略的 `.env` 文件中设置 `ANTHROPIC_API_KEY` 和 `MODEL_ID`。使用自定义 API 地址时，再设置 `ANTHROPIC_BASE_URL`。提交和拉取请求示例中应省略密钥和本地环境配置。

## 代码风格

每级缩进使用四个空格。模块和函数使用 `snake_case`，模块级常量使用 `UPPER_CASE`。新增或修改工具时，确保参数定义、处理函数签名和注册项一致。Ruff 目前仅有本地 IDE 配置，仓库没有统一的格式化或静态检查命令。

## 测试与验证

仓库目前没有自动化测试套件或覆盖率目标。运行编译检查，再启动命令行程序并输入 `q`，验证启动与退出。新增 Python 测试时，建议使用 `tests/test_*.py` 命名，并尽量模拟模型响应和子进程调用，让回归检查无需 API 密钥即可在本地运行。

## 提交与拉取请求

仓库尚未形成提交历史。提交标题使用简短的英文动词短语，例如 `Handle empty tool output`。在拉取请求中说明行为变化、列出已执行的检查，并在有相关议题时附上链接。命令行输出有变化时，可附简短的终端输出，方便审阅者核对结果。
