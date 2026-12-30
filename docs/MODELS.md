# 对话模型与向量模型

维拉使用 Chat Completions 流式接口。每个部署当前选择一个对话服务，修改配置后重启后端。下表是客户端的默认接入地址；服务商的模型权限、区域与专属套餐取决于实际账号。

| 服务及官方说明 | WIKIVELA_LLM_PROVIDER | 默认地址 |
| --- | --- | --- |
| [OpenAI](https://platform.openai.com/docs/api-reference/chat/create) | openai | https://api.openai.com/v1 |
| [DeepSeek](https://api-docs.deepseek.com/) | deepseek | https://api.deepseek.com/v1 |
| [阿里云 Qwen](https://help.aliyun.com/zh/model-studio/compatibility-of-openai-with-dashscope) | qwen | https://dashscope.aliyuncs.com/compatible-mode/v1 |
| [智谱](https://docs.bigmodel.cn/cn/guide/start/quick-start) | zhipu | https://open.bigmodel.cn/api/paas/v4 |
| [腾讯混元](https://cloud.tencent.com/document/product/1729/111007) | hunyuan | https://api.hunyuan.cloud.tencent.com/v1 |
| [Gemini](https://ai.google.dev/gemini-api/docs/openai) | gemini | https://generativelanguage.googleapis.com/v1beta/openai |
| [MiniMax](https://platform.minimaxi.com/docs/api-reference/text-openai-api) | minimax | https://api.minimax.cn/v1 |
| [NVIDIA](https://docs.api.nvidia.com/nim/reference/llm-apis) | nvidia | https://integrate.api.nvidia.com/v1 |
| [LiteLLM](https://docs.litellm.ai/docs/proxy/quick_start) | litellm | http://127.0.0.1:4000/v1 |
| [Ollama](https://docs.ollama.com/openai) | ollama | http://127.0.0.1:11434/v1 |
| 自定义兼容服务 | custom | 由部署者填写 |

## 配置

在项目根目录的本地 `.env` 填写以下字段，或使用同名环境变量。模型名必须换成账号已开通的模型 ID。选择预设时请清空旧的地址，显式地址优先。

```dotenv
WIKIVELA_LLM_PROVIDER=qwen
WIKIVELA_LLM_MODEL=your-model-id
WIKIVELA_LLM_API_KEY=your-key
WIKIVELA_LLM_BASE_URL=
```

- 使用本地 Ollama 时将 provider 改为 ollama，填写本机已安装的模型名。Ollama 和 LiteLLM 允许空密钥；有鉴权的网关仍需填写。
- 如使用混元 TokenHub、其他地域的 Qwen、MiniMax 国际站或反向代理，按账号控制台设置 WIKIVELA_LLM_BASE_URL。只使用自己信任的服务。请勿将密钥或 .env 提交到仓库。
- 配置远程服务后，相关问题和资料会发送至该服务。涉及内部资料时先核对允许的处理范围。未配置时维拉使用本地检索预览。

## 验证连接

```powershell
.\.venv\Scripts\python.exe -m scripts.check_model --list
.\.venv\Scripts\python.exe -m scripts.check_model
```

第一条仅列出预设。第二条向实际服务发送一条固定短问题，可能计费，不读取知识库。成功只说明收到了完整的非空流式回答。健康检查的 llm_configured 仅表示已配置。空流、异常截断、非正常结束会回退到检索预览。当前覆盖文本对话，未提供各厂商专用工具、多模态或推理参数。

## 向量服务

默认 BM25 与本地字符向量可直接运行。可用独立服务编码文档和问题，避免把对话凭据发送给另一家供应商。

```dotenv
WIKIVELA_EMBEDDING_BACKEND=openai_compatible
WIKIVELA_EMBEDDING_BASE_URL=https://your-trusted-endpoint.example/v1
WIKIVELA_EMBEDDING_API_KEY=your-separate-key
WIKIVELA_EMBEDDING_MODEL=your-embedding-id
```

设置独立地址后仅使用独立密钥。未指定独立地址时沿用对话服务地址和密钥，前提是它也提供 embeddings。切换向量模型后需重新导入资料。使用本地模型时，安装 requirements-optional.txt，设置 WIKIVELA_EMBEDDING_BACKEND=sentence_transformers 和相应模型名。

## 验证范围

[协议测试](../tests/test_integrations.py) 使用模拟 HTTP 响应检查请求、正文分片、思考内容过滤、异常与凭据隔离。每个真实账号仍需独立试连。
