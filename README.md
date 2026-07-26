# Personal Knowledge Base QA System

一个面向个人资料的中文 RAG 问答系统。当前版本具备可靠入库、混合检索、可解释
排名、带来源问答、SQLite 持久化，以及本地可视化对话与文档管理工作台。

> 当前版本：`0.7.0`。在阶段 4/5 能力基础上增加精确/估算 Token 记账、历史
> 回填、Redis 两级缓存与跨 Worker 协调、多进程背压、健康探针和 Sentinel
> 高可用编排；本机 `.env` 已开启全部功能。

## 当前能力

- FastAPI REST API、统一响应、标准 HTTP 状态码和全链路 Trace ID。
- PDF、TXT、Markdown、DOCX、PPTX、XLSX 上传，流式落盘限制文件大小。
- 普通文本使用中文递归分块，Office 表格转为 Markdown 并按完整行分块。
- 扫描 PDF 可用 RapidOCR 本机 CPU 识别；普通 PDF 不会重复 OCR。
- 可选语义父子分块：子块参与召回，命中后可扩展为父级上下文。
- BGE-M3 Embedding + ChromaDB 持久化稠密检索。
- Jieba + BM25 稀疏检索、可配置加权 RRF；BGE Reranker 可通过配置开启。
- Dense 距离、BM25/RRF/Reranker 分数、排名和阶段耗时统一追踪。
- 支持按 `doc_id / file_type` 过滤，Dense 与 BM25 使用相同文档白名单。
- 可选检索调试响应；不包含分块全文，默认关闭且不改变既有响应结构。
- Prompt 上下文会移除近重复分块并优先覆盖不同文档，单文档资料不足时自动补足。
- JSONL 黄金集、离线多模式对比、JSON/Markdown 报告和 Bad Case 输出。
- 黄金集 manifest 版本清单与内容哈希校验；可选 RAGAS 0.4 回答质量评估。
- 基于上下文的回答、来源文件/页码返回和全链路 Token 用量统计；问题改写、HyDE、
  最终回答三段 usage 会累加，缺失段用 tiktoken 估算并明确标记，历史零值审计
  可自动回填。
- SQLite 持久化文档、分块映射、会话与消息；重启自动恢复 BM25。
- SSE 增量回答、检索阶段状态、浏览器停止生成和客户端断开清理。
- 后端会话标题、分页列表和重命名；浏览器只保存当前会话等轻量偏好。
- 进程内 LRU + Redis 两级检索缓存；语料版本使全部 Worker 在上传、删除后重建
  BM25 并失效旧候选。
- 文档变更使用 Redis 分布式锁；问答使用单 Worker 信号量与 Redis 全局并发令牌，
  超出等待上限返回稳定 503 业务错误。
- Uvicorn 多 Worker 生产入口、连接池、熔断降级、存活/就绪探针和 Redis
  Sentinel 一主两从三哨兵示例。
- 进程内实时指标与 SQLite 跨重启累计指标，前端展示请求、Token 和估算成本。
- 标准 Prometheus 文本端点，可直接抓取累计请求、延迟、Token 与质量数据。
- 引用编号经过生成约束、流式过滤和最终校验，越界编号不会写入会话历史。
- SQLite 持久化匿名质量特征，并提供引用覆盖率、有效率与知识库一致性检查。
- 上传 MD5 去重、入库失败补偿回滚、文档删除同步清理向量与索引。
- 不加载大模型即可完成应用启动、文档列表、统计和健康检查。
- Next.js 本地工作台，支持资料多选、类型筛选、来源/检索详情和文档批量管理。
- 停机运维 CLI 支持只读校验、索引重建、完整备份、校验与恢复。

当前不支持：旧版二进制 Office 格式（DOC/PPT/XLS）、用户/租户权限，以及跨主机
共享 SQLite、原始文件和本地 Chroma 的真正多节点数据面。当前高可用范围是单主机
多 Worker 与 Redis Sentinel；跨主机扩容仍需把权威存储迁移到 PostgreSQL、对象
存储和服务化向量库。

## 架构概览

```mermaid
flowchart LR
    User[用户] --> UI[Next.js 工作台]
    UI --> API[FastAPI API]
    Client[其他客户端] --> API
    API --> DS[DocumentService]
    API --> QS[QAService]
    API --> Redis[(Redis)]

    DS --> FS[原始文件]
    DS --> DP[Loader + Splitter]
    DP --> VS[ChromaDB]
    DS --> DB[SQLite]
    DS --> BM25[内存 BM25]
    Redis -->|缓存 / 语料版本 / 锁| DS

    QS --> Chain[QA Chain]
    Chain --> HR[HybridRetriever]
    HR --> VS
    HR --> BM25
    HR --> Redis
    Chain --> LLM[OpenAI 兼容 LLM]
    QS --> DB
```

职责边界：

- ChromaDB：向量及稠密检索。
- SQLite：文档生命周期、分块与向量映射、会话历史。
- 文件系统：原始上传文件。
- 内存：可从 SQLite 重建的 BM25 派生索引。
- Redis：可丢弃的检索缓存、语料版本、分布式锁和全局并发令牌；不是业务
  Source of Truth（权威数据源）。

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

基础在线服务：

```powershell
python -m pip install -r requirements.txt
```

本仓库的全功能配置还需要：

```powershell
python -m pip install -r requirements-optional.txt
```

该文件包含 OCR、复杂文档和 RAGAS；其中 `langchain-community==0.3.31` 是
RAGAS 0.4.3 仍使用旧 VertexAI 导入路径所需的兼容锁定。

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
`EMBEDDING_LOCAL_FILES_ONLY=true`。全功能模板已开启 Reranker：

```dotenv
RERANKER_ENABLED=true
```

如启用的 Reranker 也使用本地目录，可同时设置
`RERANKER_LOCAL_FILES_ONLY=true`。

全功能模板开启以下能力；CPU 首次上传/问答会加载模型，延迟和内存占用会增加：

```dotenv
OCR_ENABLED=true
SEMANTIC_CHUNKING_ENABLED=true
PARENT_CONTEXT_ENABLED=true
QUERY_INTENT_ENABLED=true
HYDE_ENABLED=true
```

OCR 使用 PyMuPDF（页面渲染）和 RapidOCR（本机 CPU 识别）。语义分块复用已有
Embedding 模型；HyDE 会为问题生成假设文档，因此会增加一次 LLM 调用。

Redis 和并发保护的本地默认值：

```dotenv
REDIS_ENABLED=true
REDIS_MODE=standalone
REDIS_URL=redis://localhost:6379/0
REDIS_REQUIRED=false
REDIS_FAIL_OPEN=true
SERVER_WORKERS=2
CHAT_LOCAL_CONCURRENCY=4
CHAT_GLOBAL_CONCURRENCY=8
```

`REDIS_REQUIRED=false` 表示 Redis 故障时熔断并降级到进程内缓存/锁，不阻断个人
知识库；严格生产环境可设置为 `true` 并让就绪探针阻断流量。

迁移过旧数据时还要确保 `CHROMA_COLLECTION_NAME` 与原集合一致；启动日志会在
SQLite 有分块但目标集合为 0 向量时给出明确告警，可通过 `/api/v1/kb/integrity`
再次核对。

如需估算 Token 成本，按模型账单填写每百万 Token 的美元单价：

```dotenv
LLM_INPUT_COST_PER_MILLION=0
LLM_OUTPUT_COST_PER_MILLION=0
METRICS_RETENTION_DAYS=90
PROMETHEUS_ENABLED=true
```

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

先启动 Redis：

```powershell
docker compose up -d redis
docker compose ps
```

开发模式启动后端（热重载、单 Worker）：

```powershell
python run.py
```

- Swagger UI：<http://localhost:8000/docs>
- 健康检查：<http://localhost:8000/health>
- 存活探针：<http://localhost:8000/health/live>
- 就绪探针：<http://localhost:8000/health/ready>（校验 SQLite/Chroma 一致性及
  必需 Redis）

多 Worker 运行不使用热重载：

```powershell
python run_production.py
```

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
| `GET` | `/api/v1/kb/operational-stats` | 跨重启请求、Token 与成本 |
| `GET` | `/api/v1/kb/infrastructure` | Worker、Redis、缓存与并发保护 |
| `GET` | `/api/v1/kb/integrity` | SQLite/Chroma/原文件一致性 |
| `GET` | `/health/live` | 进程存活探针 |
| `GET` | `/health/ready` | SQLite 与必需 Redis 就绪探针 |
| `GET` | `/metrics` | Prometheus 0.0.4 文本指标 |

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
`debug_retrieval=true` 会额外返回实际检索问题、意图、问题改写/HyDE 状态、模式、
耗时和候选分数；多轮问答中显示的是规划后的检索文本。调试候选不包含完整分块正文，
也不会返回 HyDE 生成的假设正文。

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
├── backups/                 # 本地完整备份（Git 忽略）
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
- OCR 回退、语义父子分块、查询意图、HyDE 与父级上下文扩展。
- 跨重启指标、Prometheus 文本、版本清单漂移和备份安全校验。

## 检索评估

先导出只保存在本地的分块清单：

```powershell
python scripts/export_evaluation_chunks.py
```

参考 `evaluation/golden.example.jsonl`，用导出的 `chunk_id` 创建
`evaluation/golden.local.jsonl`。每行是一条独立 JSON；如需 RAGAS，再补充
`reference_answer` 和可选 `reference_contexts`：

```json
{"query_id":"q-001","query":"资料的核心结论是什么？","relevant_chunk_ids":["chunk-id"],"filters":{"file_types":["pdf"]}}
```

首次标注完成后生成版本清单：

```powershell
python scripts/version_evaluation_dataset.py evaluation/golden.local.jsonl `
  --dataset-id personal-kb --version 1.0.0
```

默认比较 Dense 与 Hybrid，不加载 Reranker：

```powershell
python scripts/evaluate_retrieval.py `
  --manifest evaluation/golden.local.manifest.json
```

需要评估精排时显式执行：

```powershell
python scripts/evaluate_retrieval.py --modes dense hybrid hybrid_rerank
```

报告写入 `evaluation/reports/`，包含 HitRate、Recall、MRR、nDCG、
P50/P95 检索延迟和 Top-5 Bad Case。真实黄金集、分块导出和报告均被 Git 忽略。

安装可选依赖后，可在同一版本集上运行生成质量评估：

```powershell
python -m pip install -r requirements-optional.txt
python scripts/evaluate_ragas.py `
  --dataset evaluation/golden.local.jsonl `
  --manifest evaluation/golden.local.manifest.json
```

RAGAS 会额外调用评审模型，报告可能包含问题、回答与上下文，因此只提供离线 CLI。

## 运维与灾备

本地 Redis 使用 AOF（追加日志）并由 Docker 自动重启。验证 Sentinel 高可用编排：

```powershell
docker compose -f deploy/redis-ha/docker-compose.yml config --quiet
docker compose -f deploy/redis-ha/docker-compose.yml up -d
```

应用切换配置：

```dotenv
REDIS_MODE=sentinel
REDIS_SENTINEL_NODES=localhost:26379,localhost:26380,localhost:26381
REDIS_SENTINEL_MASTER=kbqa-master
```

三个 Sentinel 应部署在相互独立的故障域；仓库 Compose 仅用于本机演练，不等价于
跨主机高可用。Redis 只保存派生状态，即使全部丢失也不影响 SQLite/Chroma/原文件。

以下命令均应在停止后端服务后运行，`check` 除外：

```powershell
# 只读比较 SQLite、原始文件与 Chroma
python scripts/kb_maintenance.py check

# 创建完整 ZIP 备份并校验
python scripts/kb_maintenance.py backup
python scripts/kb_maintenance.py validate data/backups/kb-时间戳.zip

# 从 SQLite 稳定 vector_id 重建 Chroma；执行前自动备份
python scripts/kb_maintenance.py rebuild --yes

# 恢复前先自动保存当前数据
python scripts/kb_maintenance.py restore data/backups/kb-时间戳.zip --yes
```

备份包含原始文档、SQLite 和 Chroma，可能含敏感资料，`data/backups/` 默认被 Git
忽略。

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
├── cache/                  # Redis 缓存、语料版本、锁和全局并发令牌
├── document_processor/     # Loader 与 Splitter
├── evaluator/              # 检索黄金集指标与报告
├── models/                 # Pydantic API/领域模型
├── retriever/              # BM25、RRF、Reranker
├── services/               # 文档和问答业务编排
├── storage/                # SQLite 元数据仓储
└── vectorstore/            # ChromaDB 封装
scripts/                    # 运维/迁移脚本
deploy/redis-ha/            # Redis Sentinel 本地高可用演练
docker-compose.yml          # 本地 Redis 单实例
run_production.py           # Uvicorn 多 Worker 入口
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
| Phase 4 | 完成 | Office/表格、OCR、语义父子分块、上下文压缩、意图与 HyDE |
| Phase 5 | 完成 | 版本化评估、RAGAS、跨进程指标、成本、Prometheus 与灾备 CLI |
| Phase 6 | 完成 | 独立滚动、流式状态、质量面板、来源解释与文档管理 |
| Phase 7 | 完成 | Token 修复、Redis 两级缓存、多 Worker、背压、探针与 Sentinel |

## 工程约定

- 新增功能必须同步更新 README、ARCHITECTURE 和测试。
- 代码注释与 Docstring 以中文逻辑说明为主；技术名词采用 `English（中文）` 或
  `中文（English）`，不把可读逻辑说明退化为整段英文。
- 不在模块导入阶段加载模型或执行外部网络请求。
- SQLite 是业务状态来源，BM25 是可重建派生数据，Chroma 是向量检索存储。
- 任何向量写入都必须使用稳定显式 ID，并具备失败补偿逻辑。
- `.env`、上传文件、数据库和日志不会提交到 Git；仅提交 `.env.example` 与
  数据目录的 `.gitkeep`。
