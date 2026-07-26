# Personal Knowledge Base QA System

一个面向个人资料的中文 RAG 问答系统。当前版本具备可靠入库、混合检索、可解释
排名、带来源问答、SQLite 持久化，以及本地可视化对话与文档管理工作台。

> 当前版本：`0.5.0`。阶段 4 已深化到 Office 表格和上下文压缩；阶段 5 已加入
> 引用质量审计、数据一致性检查及前端质量面板。

## 当前能力

- FastAPI REST API、统一响应、标准 HTTP 状态码和全链路 Trace ID。
- PDF、TXT、Markdown、DOCX、PPTX、XLSX 上传，流式落盘限制文件大小。
- 普通文本使用中文递归分块，Office 表格转为 Markdown 并按完整行分块。
- BGE-M3 Embedding + ChromaDB 持久化稠密检索。
- Jieba + BM25 稀疏检索、可配置加权 RRF；BGE Reranker 可通过配置开启。
- Dense 距离、BM25/RRF/Reranker 分数、排名和阶段耗时统一追踪。
- 支持按 `doc_id / file_type` 过滤，Dense 与 BM25 使用相同文档白名单。
- 可选检索调试响应；不包含分块全文，默认关闭且不改变既有响应结构。
- Prompt 上下文会移除近重复分块并优先覆盖不同文档，单文档资料不足时自动补足。
- JSONL 黄金集、离线多模式对比、JSON/Markdown 报告和 Bad Case 输出。
- 基于上下文的回答、来源文件/页码返回和 Token 用量统计。
- SQLite 持久化文档、分块映射、会话与消息；重启自动恢复 BM25。
- SSE 增量回答、检索阶段状态、浏览器停止生成和客户端断开清理。
- 后端会话标题、分页列表和重命名；浏览器只保存当前会话等轻量偏好。
- 有 TTL/LRU 上限的检索结果缓存，上传、删除和索引重建时自动失效。
- 运行指标接口与前端状态面板，展示延迟、失败、流式任务和缓存命中率。
- 引用编号经过生成约束、流式过滤和最终校验，越界编号不会写入会话历史。
- SQLite 持久化匿名质量特征，并提供引用覆盖率、有效率与知识库一致性检查。
- 上传 MD5 去重、入库失败补偿回滚、文档删除同步清理向量与索引。
- 不加载大模型即可完成应用启动、文档列表、统计和健康检查。
- Next.js 本地工作台，支持资料多选、类型筛选、来源/检索详情和文档批量管理。

当前不支持：扫描版 PDF OCR、旧版二进制 Office 格式（DOC/PPT/XLS）、
语义/父子分块、HyDE、用户权限、RAGAS 评估和生产部署。

## 架构概览

```mermaid
flowchart LR
    User[用户] --> UI[Next.js 工作台]
    UI --> API[FastAPI API]
    Client[其他客户端] --> API
    API --> DS[DocumentService]
    API --> QS[QAService]

    DS --> FS[原始文件]
    DS --> DP[Loader + Splitter]
    DP --> VS[ChromaDB]
    DS --> DB[SQLite]
    DS --> BM25[内存 BM25]

    QS --> Chain[QA Chain]
    Chain --> HR[HybridRetriever]
    HR --> VS
    HR --> BM25
    Chain --> LLM[OpenAI 兼容 LLM]
    QS --> DB
```

职责边界：

- ChromaDB：向量及稠密检索。
- SQLite：文档生命周期、分块与向量映射、会话历史。
- 文件系统：原始上传文件。
- 内存：可从 SQLite 重建的 BM25 派生索引。

详细设计、数据流和一致性策略见 [ARCHITECTURE.md](ARCHITECTURE.md)，目录职责速查见
[STRUCTURE.md](STRUCTURE.md)。

## 快速开始

### 1. 创建环境

Python 要求：`3.10 - 3.14`，开发环境使用 Python 3.12。

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.txt
```

生产运行只需要：

```powershell
python -m pip install -r requirements.txt
```

`requirements-optional.txt` 只包含尚未接入主流程的复杂文档、RAGAS 等后续功能
依赖；Office 解析已进入 `requirements.txt`。

### 2. 配置环境变量

```powershell
Copy-Item .env.example .env
```

至少填写：

```dotenv
LLM_API_KEY=replace-me
LLM_BASE_URL=https://ark.cn-beijing.volces.com/api/v3
LLM_MODEL=replace-with-endpoint-id
```

默认模型：

- Embedding：`BAAI/bge-m3`
- Reranker：`BAAI/bge-reranker-v2-m3`
- 运行设备：CPU

首次入库/检索会从 Hugging Face 官方仓库下载 Embedding 模型，并缓存到
`data/models/huggingface`。下载地址和缓存目录可显式配置：

```dotenv
HF_ENDPOINT=https://huggingface.co
HF_HOME=./data/models/huggingface
```

离线部署时，将 `EMBEDDING_MODEL` 指向已下载的本地目录，并设置
`EMBEDDING_LOCAL_FILES_ONLY=true`。Reranker 默认关闭，需要时设置：

```dotenv
RERANKER_ENABLED=true
```

如启用的 Reranker 也使用本地目录，可同时设置
`RERANKER_LOCAL_FILES_ONLY=true`。

检索默认使用两路 Top 20、等权 RRF 和最终 Top 5。CPU 环境只在显式开启时加载
Reranker，并最多精排 20 个候选：

```dotenv
RETRIEVE_TOP_K=20
RERANK_TOP_K=5
RERANK_CANDIDATE_K=20
RRF_K=60
DENSE_RRF_WEIGHT=1.0
SPARSE_RRF_WEIGHT=1.0
CONTEXT_COMPRESSION_ENABLED=true
CONTEXT_DEDUP_THRESHOLD=0.9
CONTEXT_MAX_CHUNKS_PER_DOCUMENT=2
CACHE_ENABLED=true
CACHE_TTL=3600
CACHE_MAX_ENTRIES=256
EXCEL_ROWS_PER_CHUNK=40
```

### 3. 环境检查

```powershell
python test_env.py
```

该命令不会下载模型或调用 LLM。如需额外验证真实模型网关：

```powershell
python test_env.py --check-llm
```

### 4. 启动

先启动后端：

```powershell
python run.py
```

- Swagger UI：<http://localhost:8000/docs>
- 健康检查：<http://localhost:8000/health>

另开一个 PowerShell 启动前端（Node.js 22 或更高版本）：

```powershell
Set-Location frontend
Copy-Item .env.example .env.local
npm install
npm run dev
```

- 本地工作台：<http://localhost:3000>
- `NEXT_PUBLIC_API_BASE_URL` 默认指向 `http://localhost:8000`

## API

所有业务响应均采用：

```json
{
  "code": 0,
  "message": "success",
  "data": {},
  "trace_id": "a1b2c3d4"
}
```

| 方法 | 路径 | 功能 |
|---|---|---|
| `POST` | `/api/v1/document/upload` | 上传并索引文档 |
| `GET` | `/api/v1/document/list` | 文档列表 |
| `DELETE` | `/api/v1/document/{doc_id}` | 删除文档及其向量 |
| `POST` | `/api/v1/chat` | 非流式知识库问答 |
| `POST` | `/api/v1/chat/stream` | SSE 流式知识库问答 |
| `GET` | `/api/v1/chat/sessions` | 分页获取会话标题与摘要 |
| `PATCH` | `/api/v1/chat/sessions/{session_id}` | 修改会话标题 |
| `GET` | `/api/v1/chat/history/{session_id}` | 获取会话历史 |
| `DELETE` | `/api/v1/chat/history/{session_id}` | 删除会话历史 |
| `GET` | `/api/v1/kb/stats` | SQLite/Chroma 数量统计 |
| `GET` | `/api/v1/kb/runtime-metrics` | 当前进程运行指标 |
| `GET` | `/api/v1/kb/quality-stats` | 跨重启问答质量聚合 |
| `GET` | `/api/v1/kb/integrity` | SQLite/Chroma/原文件一致性 |

问答示例：

```json
{
  "query": "这份资料的核心结论是什么？",
  "session_id": null,
  "stream": false,
  "filters": {
    "doc_ids": [],
    "file_types": ["pdf"]
  },
  "debug_retrieval": true
}
```

过滤字段内部为 OR，`doc_ids` 与 `file_types` 之间为 AND。空对象表示不过滤。
`debug_retrieval=true` 会额外返回实际检索问题、模式、耗时和候选分数；多轮问答中
显示的是问题改写后的检索文本。调试候选不包含完整分块正文。

`doc_ids` 必须来自 `/api/v1/document/list`，不要使用 Swagger 示例中的占位文本。
不存在或尚未 ready 的 ID 会被忽略；如果同时存在有效文件类型，系统按该类型继续
检索，并通过 `filter_notice` 明确提示范围已降级。仅有无效 ID、文件类型无文档或
有效 ID 与类型交集为空时返回参数错误，不会静默扩大到全知识库。过滤解析发生在
会话历史加载和问题改写之前，因此无效范围不会额外调用 LLM。

不带过滤的正确 curl 示例：

```powershell
curl.exe -X POST "http://localhost:8000/api/v1/chat" `
  -H "Content-Type: application/json" `
  -d '{"query":"如何构建RAG与知识库","session_id":null,"stream":false,"debug_retrieval":false}'
```

流式问答使用独立 SSE 接口：

```powershell
curl.exe -N -X POST "http://localhost:8000/api/v1/chat/stream" `
  -H "Accept: text/event-stream" `
  -H "Content-Type: application/json" `
  -d '{"query":"如何构建RAG与知识库","session_id":null,"stream":true,"debug_retrieval":true}'
```

事件顺序为 `meta → status → delta... → done`，业务失败在连接建立后通过
`error` 事件返回。普通 `/api/v1/chat` 仍要求 `stream=false`。

## 数据与旧版本迁移

```text
data/
├── uploads/                 # 原始文件
├── chroma_db/               # Chroma 向量数据
├── models/huggingface/      # Hugging Face 模型缓存
└── sqlite/
    └── knowledge_base.db    # 文档、分块、会话元数据
```

如果工作区来自旧版本，Chroma 中可能已有向量但 SQLite 没有对应记录。先预览：

```powershell
python scripts/migrate_legacy_chroma.py
```

确认来源分组后执行：

```powershell
python scripts/migrate_legacy_chroma.py --apply
```

迁移只补 SQLite 映射，不重新计算或删除向量。完成后重启服务以恢复 BM25。

## 测试

```powershell
pytest
pytest --cov=backend --cov-report=term-missing
Set-Location frontend
npm test
```

测试不依赖真实 LLM、Embedding 下载或生产 Chroma 数据，覆盖：

- SQLite 文档/分块/会话生命周期。
- 上传 ID 映射、MD5 去重、删除和失败回滚。
- BM25 + 稠密检索融合与零分过滤。
- 问答来源、Token 用量和无上下文短路。
- Trace ID 一致性。
- 模型加载错误透传，以及向量回滚不重复加载 Embedding。
- 过滤语义、Dense/BM25 分数、加权 RRF 和 Reranker 候选裁剪。
- 检索调试响应、黄金集指标和 Bad Case 报告。
- 过滤降级提示、无效范围早期失败和 OpenAPI 安全示例。
- 前端过滤请求构造、范围告警、双路由服务端渲染和生产构建。

## 检索评估

先导出只保存在本地的分块清单：

```powershell
python scripts/export_evaluation_chunks.py
```

参考 `evaluation/golden.example.jsonl`，用导出的 `chunk_id` 创建
`evaluation/golden.local.jsonl`。每行是一条独立 JSON：

```json
{"query_id":"q-001","query":"资料的核心结论是什么？","relevant_chunk_ids":["chunk-id"],"filters":{"file_types":["pdf"]}}
```

默认比较 Dense 与 Hybrid，不加载 Reranker：

```powershell
python scripts/evaluate_retrieval.py
```

需要评估精排时显式执行：

```powershell
python scripts/evaluate_retrieval.py --modes dense hybrid hybrid_rerank
```

报告写入 `evaluation/reports/`，包含 HitRate、Recall、MRR、nDCG、
P50/P95 检索延迟和 Top-5 Bad Case。真实黄金集、分块导出和报告均被 Git 忽略。

## 常见问题

### 首次上传提示 Embedding 模型加载失败

先确认运行环境能够访问 `HF_ENDPOINT`。项目默认使用
`https://huggingface.co`，不再硬编码第三方镜像。如果服务器不能访问外网，请提前
下载模型，将 `EMBEDDING_MODEL` 配置为本地目录，并开启
`EMBEDDING_LOCAL_FILES_ONLY`。错误响应会返回业务码 `50005` 和 `trace_id`，
完整底层异常只记录在服务日志中。

## 项目结构

```text
backend/
├── api/                    # HTTP 路由与线程池边界
├── chains/                 # 问题改写、Prompt 和答案生成
├── core/                   # 配置、依赖工厂、日志、异常、响应
├── document_processor/     # Loader 与 Splitter
├── evaluator/              # 检索黄金集指标与报告
├── models/                 # Pydantic API/领域模型
├── retriever/              # BM25、RRF、Reranker
├── services/               # 文档和问答业务编排
├── storage/                # SQLite 元数据仓储
└── vectorstore/            # ChromaDB 封装
scripts/                    # 运维/迁移脚本
evaluation/                 # 黄金集示例与本地评估输出
tests/                      # 自动化测试
frontend/
├── app/                    # 对话与文档管理路由、全局样式
├── components/             # 工作台面板、消息、来源与上传交互
├── lib/                    # 类型安全 API、请求构造与本地会话索引
└── tests/                  # 单元、组件与服务端渲染测试
```

## 开发路线图

| 阶段 | 状态 | 内容 |
|---|---|---|
| Phase 0 | 完成 | 项目骨架、配置、日志、异常与依赖基线 |
| Phase 1 | 完成 | 持久化 MVP、上传/检索/问答/删除闭环 |
| Phase 2 | 完成 | 过滤、可解释排名、加权 RRF、黄金集与 Bad Case |
| Phase 3 | 完成 | SSE、取消、会话分页/标题、检索缓存与失效 |
| Phase 4 | 部分完成 | Office、表格保留、近重复压缩和来源多样性；OCR/HyDE 待评估 |
| Phase 5 | 部分完成 | 运行指标、引用质量审计和数据一致性；RAGAS 尚未接入 |
| Phase 6 | 完成 | 独立滚动、流式状态、质量面板、来源解释与文档管理 |

## 工程约定

- 新增功能必须同步更新 README、ARCHITECTURE 和测试。
- 不在模块导入阶段加载模型或执行外部网络请求。
- SQLite 是业务状态来源，BM25 是可重建派生数据，Chroma 是向量检索存储。
- 任何向量写入都必须使用稳定显式 ID，并具备失败补偿逻辑。
- `.env`、上传文件、数据库和日志不会提交到 Git；仅提交 `.env.example` 与
  数据目录的 `.gitkeep`。
