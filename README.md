# m-agent

## 启动

```bash
pip install -r requirements.txt
python main.py
```

每次启动会在项目的 `logs/` 目录创建一个 UTF-8 日志文件，终端会显示文件路径。模型响应、工具调用和工具输出预览会写入该文件，最终回答仍显示在终端。

## 配置

在 `.env` 中填写：

| 变量 | 说明 |
|---|---|
| `ANTHROPIC_API_KEY` | API Key |
| `MODEL_ID` | 模型 ID |
| `ANTHROPIC_BASE_URL` | 可选，自建代理地址 |

`.env` 含密钥，已加入 `.gitignore`，不会提交。
