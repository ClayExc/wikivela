# Personal Knowledge Base QA System

面向个人资料的中文 RAG（检索增强生成）问答系统：支持多格式文档入库、
Dense + BM25 + RRF 混合检索、可验证引用、流式对话、质量监控和本地可视化工作台。

> 当前版本：`0.8.0`。本版本修复 CPU Reranker（重排模型）长时间阻塞，
> 并增加 A2A 1.0 HTTP+JSON Subagent（子智能体）兼容入口。

## 核心能力

- 支持 PDF、TXT、Markdown、DOCX、PPTX、XLSX；可选扫描 PDF OCR。
- BGE-M3 Dense、Jieba/BM25、加权 RRF 与可选 BGE Reranker。
- Reranker 有独立线程、超时降级与熔断保护，不再让问答无限停在检索阶段。
- 支持 `doc_id / file_type` 过滤、查询改写、意图识别、HyDE 和父级上下文。
- 引用编号经过流式过滤与最终校验，不存在的引用不会写入会话。
- SQLite 保存文档、分块、会话和匿名质量审计；Chroma 保存向量。
- Redis 提供二级缓存、跨 Worker 语料版本、分布式锁和全局并发保护。
- SSE 流式回答支持进度、主动停止、前端空闲超时和重复提交保护。
- 前端提供对话、资料多选、来源解释、文档管理和运行指标面板。
- 提供 Prometheus 指标、黄金集评估、备份/恢复和数据一致性检查。
- 提供 Agent Card、A2A 同步消息、任务查询和 `messageId` 幂等复用。

当前数据面适合单机多 Worker。真正跨主机扩容前，需要把 SQLite、原始文件和
本地 Chroma 分别迁移到共享数据库、对象存储和服务化向量数据库。

## 架构概览

```mermaid
flowchart LR
    User[用户] --> UI[Next.js 工作台]
    Orchestrator[多 Agent 编排平台] --> A2A[A2A Subagent 入口]
    UI --> API[FastAPI]
    A2A --> QA[QAService]
    API --> QA
    API --> DOC[DocumentService]
    QA --> RET[HybridRetriever]
    RET --> CHROMA[(Chroma)]
    RET --> BM25[内存 BM25]
    QA --> LLM[OpenAI 兼容 LLM]
    QA --> SQLITE[(SQLite)]
    DOC --> SQLITE
    DOC --> CHROMA
    API --> REDIS[(Redis)]
```

- SQLite 是业务状态的 Source of Truth（权威来源）。
- Chroma、BM25 和 Redis 缓存均为可校验或可重建的数据。
- Redis 不是业务数据库；默认故障时熔断并降级为进程内能力。

完整分层与一致性设计见 [ARCHITECTURE.md](ARCHITECTURE.md)，目录、配置、完整
路由、迁移、评估和运维命令见 [STRUCTURE.md](STRUCTURE.md)。

## 五分钟启动

要求：Python `3.10 - 3.14`、Node.js `22+`、Docker（用于本地 Redis）。

### 1. 安装后端

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.txt
python -m pip install -r requirements-optional.txt
Copy-Item .env.example .env
```

至少填写：

```dotenv
LLM_API_KEY=replace-me
LLM_BASE_URL=https://ark.cn-beijing.volces.com/api/v3
LLM_MODEL=replace-with-endpoint-id
```

首次使用 BGE-M3 会下载模型到 `data/models/huggingface`。离线环境请把模型配置
指向本地目录，并开启对应的 `*_LOCAL_FILES_ONLY`。

### 2. 启动 Redis 与后端

```powershell
docker compose up -d redis
python test_env.py
python run.py
```

生产式多 Worker 本机运行使用：

```powershell
python run_production.py
```

### 3. 启动前端

```powershell
Set-Location frontend
Copy-Item .env.example .env.local
npm install
npm run dev
```

常用地址：

- 工作台：<http://localhost:3000>
- Swagger：<http://localhost:8000/docs>
- 健康检查：<http://localhost:8000/health>
- 就绪检查：<http://localhost:8000/health/ready>
- Agent Card：<http://localhost:8000/.well-known/agent-card.json>
- Prometheus：<http://localhost:8000/metrics>

## 常用调用

不带过滤的普通问答：

```powershell
curl.exe -X POST "http://localhost:8000/api/v1/chat" `
  -H "Content-Type: application/json" `
  -d '{"query":"如何构建 RAG 与知识库？","session_id":null,"stream":false,"debug_retrieval":false}'
```

`doc_ids` 必须来自 `/api/v1/document/list`。字段内部为 OR，
`doc_ids` 与 `file_types` 之间为 AND；不要发送 Swagger 占位值 `"string"`。
完整过滤降级规则见 [STRUCTURE.md](STRUCTURE.md#问答过滤规则)。

流式问答：

```powershell
curl.exe -N -X POST "http://localhost:8000/api/v1/chat/stream" `
  -H "Accept: text/event-stream" `
  -H "Content-Type: application/json" `
  -d '{"query":"如何构建 RAG 与知识库？","session_id":null,"stream":true,"debug_retrieval":true}'
```

A2A Subagent 调用：

```powershell
curl.exe -X POST "http://localhost:8000/a2a/message:send" `
  -H "Content-Type: application/a2a+json" `
  -H "A2A-Version: 1.0" `
  -d '{"message":{"messageId":"msg-001","role":"ROLE_USER","parts":[{"text":"总结资料中的 Agent 架构"}]}}'
```

当前 A2A 适配层支持能力发现、同步 `message:send`、任务查询与消息幂等；
能力卡会明确声明暂不支持流式、推送通知和跨请求取消。

## 验证

```powershell
pytest
pytest --cov=backend --cov-report=term-missing
Set-Location frontend
npm test
```

测试默认不会下载模型或调用真实 LLM；需要验证真实网关时执行：

```powershell
python test_env.py --check-llm
```

## 文档导航

| 文档 | 适合查找 |
|---|---|
| [STRUCTURE.md](STRUCTURE.md) | 目录职责、环境变量、完整 API、迁移、评估、运维命令 |
| [ARCHITECTURE.md](ARCHITECTURE.md) | 分层、数据流、并发、一致性、高可用与演进路线 |
| [frontend/README.md](frontend/README.md) | 前端结构、开发命令与交互边界 |
| [evaluation/golden.example.jsonl](evaluation/golden.example.jsonl) | 黄金集标注格式示例 |

## 主要路由

| 方法 | 路径 | 用途 |
|---|---|---|
| `POST` | `/api/v1/document/upload` | 上传并索引文档 |
| `GET` | `/api/v1/document/list` | 获取真实 `doc_id` |
| `POST` | `/api/v1/chat` | 非流式问答 |
| `POST` | `/api/v1/chat/stream` | SSE 流式问答 |
| `GET` | `/api/v1/kb/runtime-metrics` | 当前 Worker 运行状态 |
| `GET` | `/api/v1/kb/infrastructure` | Redis、Worker 和并发状态 |
| `GET` | `/.well-known/agent-card.json` | Subagent 能力发现 |
| `POST` | `/a2a/message:send` | A2A 同步委派 |
| `GET` | `/a2a/tasks/{task_id}` | 查询 A2A 任务结果 |

## 工程约定

- 注释和 Docstring 以中文逻辑说明为主，技术名词可使用
  `English（中文）` 或 `中文（English）`。
- 新增后端监控或统计时，同步在前端运行状态面板提供可理解的展示。
- 不在模块导入阶段加载模型或执行外部网络请求。
- 向量写入必须使用稳定显式 ID，并具备失败补偿。
- `.env`、上传文件、数据库、模型、日志和真实评估数据不会提交到 Git。
