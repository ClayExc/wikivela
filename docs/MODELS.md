# 对话模型与向量模型

维拉使用 Chat Completions 流式接口。每个部署选择一个对话服务。v0.3 开发版支持在单进程工作台中切换并立即生效。修改环境变量后仍需重启。下表是默认接入地址，服务商的模型权限、区域与专属套餐取决于实际账号。

## 在工作台切换对话模型

使用系统管理员账号打开「模型设置」，选择服务商并填写模型 ID。核对请求目标后点「试连」。服务端只发送固定短问题，可能计费。成功后五分钟内点击「启用配置」。遇到故障可点「恢复上次配置」。首次从未配置状态启用后，恢复会回到本地检索预览。

部署者可以在本地环境变量 WIKIVELA_PROVIDER_KEYS 中按服务商代号预配 JSON 映射，例如 `{"qwen":"替换为实际密钥"}`。密钥留在服务端，网页不接收密钥或自定义地址。当前环境选中的服务优先使用 WIKIVELA_LLM_API_KEY，其他服务使用各自的映射项。切换时不会把现有服务的密钥复制给另一家。自定义地址仅从部署配置取得。

工作台的选择保存在当前 SQLite 库，优先于启动时的默认对话选择。数据库保存服务商代号、模型 ID 和目标标识，不保存密钥。地址变更后请重新试连。试连凭证仅在当前进程有效。多进程部署的热更新尚未支持。命令行 check_model 检查环境配置，工作台试连检查页面选中的配置。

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

设置独立地址后仅使用独立密钥。未指定独立地址时沿用启动环境中的对话地址和密钥，前提是它也提供 embeddings。网页切换对话模型不会改变向量服务。使用本地模型时，安装 requirements-optional.txt，设置 WIKIVELA_EMBEDDING_BACKEND=sentence_transformers 和相应模型名。

### 升级旧库或更换向量模型

旧版片段缺少完整编码器标识。检索范围内存在不兼容片段时，维拉对该次请求仅使用关键词。请先停止服务、备份整个数据目录，并在副本上演练。确认 WIKIVELA_DATA_DIR 指向正确目录，确认目标模型后执行以下命令。第二条会修改当前库。

```powershell
.\.venv\Scripts\python.exe -m scripts.reindex_vectors
.\.venv\Scripts\python.exe -m scripts.reindex_vectors --apply --backup "$env:TEMP\wikivela-before-reindex.sqlite"
```

备份路径必须不存在，请妥善保管数据库快照。远程向量服务还需显式传入 `--allow-remote`，会把所有活跃就绪分块发送到配置的向量服务。重建期间暂停写入。新向量完整生成后在单个事务中切换，失败时保留原向量。恢复时停止服务并用完整备份还原原数据目录和模型配置。数据库快照本身不包含上传文件。重启后在「检索检查」中复测。

## 验证范围

[协议测试](../tests/test_integrations.py) 使用模拟 HTTP 响应检查请求、正文分片、思考内容过滤、异常与凭据隔离。每个真实账号仍需独立试连。
