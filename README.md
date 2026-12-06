# m-agent

## 启动

```bash
pip install -r requirements.txt
python main.py
```

## 配置

在 `.env` 中填写：

| 变量 | 说明 |
|---|---|
| `ANTHROPIC_API_KEY` | API Key |
| `MODEL_ID` | 模型 ID |
| `ANTHROPIC_BASE_URL` | 可选，自建代理地址 |

`.env` 含密钥，已加入 `.gitignore`，不会提交。
