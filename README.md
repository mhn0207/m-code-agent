# m-agent

## 启动

```bash
pip install -r requirements.txt
python main.py
```

每次启动会在项目的 `logs/` 目录创建一个 UTF-8 日志文件，终端会显示文件路径。模型响应、工具调用和工具输出预览会写入该文件，最终回答仍显示在终端。

在 Windows 上，命中拒绝表的命令会直接被阻止。其余 `bash` 调用以及覆盖或编辑已有文件的操作，都会在执行前提示 `是否允许？[y/N]`。输入 `y` 或 `yes` 放行本次调用，直接回车则拒绝。确认结果会写入本次日志。

`read_file` 会拒绝读取 `.env`，文件工具也会拒绝写入项目外的路径。手动批准的 shell 命令仍以当前 Windows 用户的权限执行。命令拒绝表基于文本匹配。

## 配置

在 `.env` 中填写：

| 变量 | 说明 |
|---|---|
| `ANTHROPIC_API_KEY` | API Key |
| `MODEL_ID` | 模型 ID |
| `ANTHROPIC_BASE_URL` | 可选，自建代理地址 |

`.env` 含密钥，已加入 `.gitignore`，不会提交。
