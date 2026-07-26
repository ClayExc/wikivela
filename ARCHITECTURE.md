# Personal Knowledge Base QA System — Architecture

> 文档版本：0.6
>
> 对应应用版本：0.5.0
>
> 最后更新：2026-07-25

本文描述当前已经实现的架构，并把后续设计明确标为路线图，避免把规划误认为现状。

## 1. 目标与边界

系统面向单机/单租户的个人知识库，核心目标是：

1. 将 PDF、TXT、Markdown 和现代 Office 文档解析、分块并可靠写入知识库。
2. 通过稠密向量和 BM25 混合检索回答问题。
3. 返回可追溯的来源文件和页码。
4. 让文档、分块映射和会话在服务重启后仍可恢复。
5. 模型不可用时，健康检查和知识库管理仍能启动。
6. 让检索质量可过滤、可解释、可离线度量。
7. 用本地 Web 工作台降低资料选择、来源核查和文档维护成本。
8. 通过 SSE、缓存和运行指标改善等待体验与本地排障效率。

当前明确不包含：

- 用户、租户、权限和配额。
- OCR 及图片/音频等多模态检索。
- 旧版 DOC/PPT/XLS，以及带宏或加密 Office 文档。
- 多进程共享缓存和分布式可观测平台。
- 分布式任务队列、水平扩容和高可用部署。
- RAGAS 自动评估与生产级前端部署。

## 2. 系统上下文

```mermaid
flowchart TD
    User[用户] --> UI[Next.js 本地工作台]
    UI -->|REST / SSE / multipart| API[FastAPI]
    UI --> Local[(浏览器 LocalStorage)]
    Client[其他客户端] -->|REST multipart/json| API
    API --> Services[业务服务]
    Services --> Processor[文档处理]
    Services --> Retrieval[混合检索]
    Services --> Chains[问答链]
    Services --> SQLite[(SQLite)]
    Services --> Files[(原始文件)]
    Processor --> Chroma[(ChromaDB)]
    Retrieval --> Chroma
    Retrieval --> BM25[内存 BM25]
    Chains --> LLM[OpenAI 兼容 LLM]
    SQLite -->|启动恢复| BM25
```

### 存储职责

| 存储 | 权威数据 | 可重建 |
|---|---|---|
| SQLite | 文档状态、分块内容、vector ID、会话和消息 | 否 |
| ChromaDB | Embedding 向量和检索元数据 | 可从原文件重新入库 |
| 文件系统 | 用户上传的原始文件 | 否 |
| 内存 BM25 | 稀疏检索索引 | 是，从 SQLite chunks 重建 |

SQLite 是业务元数据的 Source of Truth。Chroma 不承担文档列表和会话管理。

## 3. 分层与依赖方向

```text
Frontend / API
 ↓
Services
 ↓
Domain/Processing/Retrieval
 ↓
Storage + Model Providers
```

### API 层

职责：

- FastAPI 参数解析和 Pydantic 校验。
- 把同步的文件解析、Embedding、检索和 LLM 调用放入线程池。
- 统一响应，不直接编排业务存储。

关键模块：

- `backend/api/document.py`
- `backend/api/chat.py`
- `backend/api/knowledge_base.py`

### Frontend 层

`frontend/` 使用 Next.js App Router 和 TypeScript，负责用户交互与 API 状态，不复制
后端业务规则：

- `/`：左侧资料多选、中间问答、右侧来源与检索解释；移动端侧栏变为可访问抽屉。
- `/documents`：上传、状态展示、文档多选、批量删除和“用于新对话”。
- TanStack Query 缓存文档、会话和统计；统一客户端解析 JSON 与 SSE、业务码和 Trace ID。
- 会话列表和标题来自后端 SQLite；浏览器只保存当前会话、轻量回退索引和待带入文档 ID。
- “全部资料”不发送 `filters`，指定范围只使用文档列表接口返回的真实 `doc_id`。
- 页头运行状态面板每 10 秒刷新聚合指标，不展示问题、文档内容或会话 ID。

### Service 层

`DocumentService` 协调文件、解析、Chroma、SQLite 和 BM25；`QAService` 协调历史、
Retriever、QA Chain 和消息持久化。

Service 通过构造器依赖具体组件。`core/deps.py` 负责生产环境单例，测试可直接注入
Fake，避免导入真实模型。

### Processing 层

Loader 只做格式解析，输出：

```python
Document(
    page_content="...",
    metadata={"source": "guide.pdf", "page": 3},
)
```

Loader 不生成业务 ID。Service 在分块后统一写入：

```text
doc_id       文档级 UUID
chunk_id     分块级 UUID
vector_id    与 chunk_id 相同
chunk_index  文档内顺序
```

当前 Loader：

- `PDFLoader`
- `TextLoader`：TXT 和 Markdown
- `DOCXLoader`：按章节提取段落，表格转为 Markdown
- `PPTXLoader`：按幻灯片提取文本框和表格
- `XLSXLoader`：只读加载工作表，按配置行数生成表格块

当前 Splitter：

- `StructureAwareSplitter` 为默认入口。
- 普通文本委托 `RecursiveChineseSplitter`，优先级为段落 → 换行 → 中文标点 → 字符。
- Markdown 表格只在完整行之间切分，超长表格的后续块重复表头。

### Retrieval 层

一次查询并行执行：

```mermaid
flowchart LR
    Q[Query] --> Dense[Chroma Top 20]
    Q --> Sparse[BM25 Top 20]
    Dense --> RRF[加权 RRF 融合]
    Sparse --> RRF
    RRF --> Choice{Reranker 开启?}
    Choice -->|否| Top5[融合 Top 5]
    Choice -->|是| Rerank[BGE CrossEncoder]
    Rerank --> Top5
```

检索约束：

- BM25 零分结果直接过滤。
- RRF 优先用 `chunk_id` 去重，历史数据回退到内容 SHA-256。
- Dense 保留距离，BM25/RRF/Reranker 保留分数和各自排名。
- 文档/类型过滤先由 SQLite 解析为 doc_id 白名单，再同时作用于两路召回。
- Reranker 默认关闭，避免不可见的首次加载延迟。
- 启用 Reranker 时只处理融合 Top 20，最终返回 Top 5。
- 服务启动只恢复 BM25，不加载 Embedding 或 Reranker。
- 查询、模式、过滤白名单、检索参数和语料版本共同组成缓存键。
- 缓存采用进程内 TTL + 有限 LRU；上传、删除或 BM25 重建会提升版本并清空缓存。
- Prompt 前使用字符 n-gram 去除高度重叠分块，并优先选择不同 doc_id；若知识库
  只有单篇长文档，再按原排名补足，避免为了多样性损失上下文。

### Chain 层

QA Chain 包含：

1. 有历史时将最新问题改写为独立问题。
2. 调用 HybridRetriever。
3. 无上下文时直接返回固定答案，不调用 LLM。
4. 将分块按稳定编号写入 Prompt。
5. 调用 ChatModel，解析答案和 Token usage。

引用仍是“检索分块编号 + 来源列表”，但生成 Prompt 会声明合法编号上限，流式和
非流式出口都会移除越界数字引用。该校验保证编号存在，不等价于句子级事实对齐。

## 4. 启动与依赖生命周期

`core/deps.py` 使用 `lru_cache` 管理进程内单例：

```text
MetadataStore       启动初始化 schema
HybridRetriever     启动从 SQLite 恢复 BM25
RetrievalCache      首次检索写入，语料变化时清空
DocumentProcessor   首次依赖时创建，轻量
VectorStoreManager  轻量创建
Embedding           首次向量操作时加载
LLM                 首次需要生成答案时创建
Reranker            配置开启且首次精排时加载
```

Embedding/Reranker 在导入 Hugging Face 客户端前统一配置官方 endpoint 和项目内
缓存目录。模型加载失败使用独立业务异常，不会被向量库异常覆盖。向量删除直接操作
Chroma collection，不依赖 Embedding，因此入库补偿不会再次触发模型下载。

这保证以下接口不依赖模型下载或 LLM API：

- `/health`
- 文档列表
- 会话历史
- 会话列表
- 运行指标
- SQLite 统计

## 5. 数据模型

### SQLite schema

```mermaid
erDiagram
    DOCUMENTS ||--o{ CHUNKS : contains
    SESSIONS ||--o{ MESSAGES : contains
    SESSIONS ||--o{ QA_AUDITS : audits

    DOCUMENTS {
        text doc_id PK
        text filename
        text file_type
        int file_size
        text upload_time
        int chunk_count
        text status
        text md5 UK
        text save_path
    }

    CHUNKS {
        text chunk_id PK
        text doc_id FK
        text vector_id UK
        text content
        int page
        int chunk_index
        text metadata_json
    }

    SESSIONS {
        text session_id PK
        text title
        text created_at
        text updated_at
    }

    MESSAGES {
        int id PK
        text session_id FK
        text role
        text content
        text created_at
    }

    QA_AUDITS {
        int id PK
        text session_id FK
        text created_at
        int source_count
        int citations_total
        int citations_valid
        int citations_invalid
        int total_tokens
        real retrieval_ms
        real elapsed_ms
        int context_candidates
        int context_selected
    }
```

数据库启用：

- `PRAGMA foreign_keys = ON`
- WAL journal
- 文档 MD5 条件唯一索引
- chunk 的 doc_id 索引
- `user_version=3`；旧库启动时幂等增加 `sessions.title` 和 `qa_audits`
- message 的 session_id/id 组合索引

时间统一以带时区的 UTC ISO-8601 保存。

### API 模型

主要模型：

- `DocumentMeta`
- `ChatRequest`
- `ChatResponse`
- `SourceInfo`
- `Usage`
- `ChatMessage`
- `KnowledgeBaseStats`
- `RetrievalFilter`
- `RetrievalDebug`
- `FilterNotice`
- `ResolvedRetrievalFilter`（内部过滤解析结果）

## 6. 核心流程

### 文档上传

```mermaid
sequenceDiagram
    participant C as Client
    participant A as API
    participant S as DocumentService
    participant F as FileSystem
    participant P as Processor
    participant V as Chroma
    participant D as SQLite
    participant B as BM25

    C->>A: multipart upload
    A->>S: UploadFile.file
    S->>F: 分块写入 + 大小限制 + MD5
    S->>D: MD5 去重
    S->>D: INSERT processing
    S->>P: parse + split
    S->>S: 生成 doc/chunk/vector ID
    S->>V: add_documents(ids=chunk_ids)
    S->>D: chunks + status=ready
    S->>B: rebuild
    S-->>A: DocumentMeta
    A-->>C: 统一响应
```

失败补偿：

- 保存/解析失败：删除临时原文件和 processing 元数据。
- Chroma 成功、SQLite 失败：按显式 vector ID 删除已写向量。
- BM25 更新失败：保留已持久化文档并记录错误；重启时从 SQLite 恢复。

### 文档删除

删除顺序：

1. 从 SQLite 读取文档和 vector IDs。
2. 删除 Chroma 向量；失败则保留 SQLite/原文件，允许重试。
3. 删除 SQLite 文档，外键级联清理 chunks。
4. 从 BM25 移除该 doc_id。
5. 删除原始文件；文件删除失败只记录待人工清理日志。

### 问答

1. SQLite 在读取历史或调用 LLM 前解析过滤条件。
2. 无过滤时使用全库；无效 ID 可被丢弃并保留有效文件类型，生成 `FilterNotice`。
3. 显式过滤最终为空时返回参数错误，禁止扩大到全库。
4. 从 SQLite 读取最近 `max_history_turns * 2` 条消息。
5. 有历史时调用 LLM 改写问题。
6. 并行执行 Chroma/BM25 统一白名单检索并加权 RRF 融合。
7. 可选对候选池执行 Rerank。
8. 无上下文直接返回固定答案；有上下文则调用 LLM，解析 usage 和来源。
9. 按需返回不含分块全文的检索调试数据，调试条件使用实际生效范围。
10. 成功后原子写入 user/assistant 两条消息。

## 7. API 与错误语义

### 路由

| 方法 | 路径 | 状态 |
|---|---|---|
| POST | `/api/v1/document/upload` | 已实现 |
| GET | `/api/v1/document/list` | 已实现 |
| DELETE | `/api/v1/document/{doc_id}` | 已实现 |
| POST | `/api/v1/chat` | 已实现，非流式 |
| POST | `/api/v1/chat/stream` | 已实现，SSE `meta/status/delta/done/error` |
| GET | `/api/v1/chat/sessions` | 已实现，分页摘要 |
| PATCH | `/api/v1/chat/sessions/{session_id}` | 已实现，修改标题 |
| GET | `/api/v1/chat/history/{session_id}` | 已实现 |
| DELETE | `/api/v1/chat/history/{session_id}` | 已实现 |
| GET | `/api/v1/kb/stats` | 已实现 |
| GET | `/api/v1/kb/runtime-metrics` | 已实现，进程内聚合指标 |
| GET | `/api/v1/kb/quality-stats` | 已实现，匿名质量聚合 |
| GET | `/api/v1/kb/integrity` | 已实现，只读一致性检查 |
| POST | `/api/v1/document/{doc_id}/reindex` | 规划中 |
| POST | `/api/v1/evaluate/run` | 规划中 |

### 统一响应

```json
{
  "code": 0,
  "message": "success",
  "data": {},
  "trace_id": "a1b2c3d4"
}
```

HTTP 状态和业务错误码同时保留：

| 场景 | HTTP | 业务码 |
|---|---:|---:|
| 参数错误 | 400/422 | 40001/42201 |
| 不支持格式 | 415 | 40002 |
| 文件过大 | 413 | 40003 |
| 文档/会话不存在 | 404 | 40401/40402 |
| 重复文档 | 409 | 40901 |
| LLM 网关失败 | 502 | 50001 |
| 向量/SQLite 异常 | 500 | 50002/50004 |
| Embedding/Reranker 加载失败 | 503 | 50005 |

响应头和响应体使用同一个 Trace ID。未知异常不会把内部错误细节返回客户端。

`ChatRequest.filters` 支持 `doc_ids` 和 `file_types`；字段内为 OR，字段间为 AND。
`debug_retrieval` 默认关闭，开启后返回实际检索 query、模式、阶段耗时与候选分数。
不存在/非 ready 的 doc_id 被忽略后，如果文件类型仍有效，则成功响应增加
`filter_notice`，并输出结构化 WARNING。仅无效 ID、类型无文档、或有效 ID 与类型
交集为空时返回 `40001`；过滤校验早于历史加载和问题改写。

## 8. 并发与性能

- FastAPI 路由是 async，所有同步重任务通过 Starlette 线程池运行。
- 稠密和 BM25 检索使用独立双线程并行召回。
- SQLite 每次操作使用短连接、WAL 和 30 秒 busy timeout。
- BM25 重建期间通过 `RLock` 保护文档快照。
- 上传按 1 MiB 块写入，超出上限立即终止。
- 模型采用延迟加载，首个向量请求和首个精排请求仍有冷启动成本。
- Reranker 候选池默认限制为 20，避免 CPU 对全部融合结果精排。
- SSE 的同步 LLM 生成器逐次在线程池取值；客户端断开时关闭生成器并记录取消。
- 运行指标使用有限 1000 条延迟窗口计算平均值和 P95，服务重启后清零。

当前版本仍以单进程为目标。多 worker 会拥有多个 BM25 副本，文档更新无法主动广播；
进入水平扩容前需要引入索引版本/事件通知或把稀疏检索迁移到独立服务。

## 9. 测试策略

自动化测试不依赖真实模型、外部 API 或生产数据：

- MetadataStore：schema、级联删除、重启恢复、历史截取。
- DocumentService：安全文件名、显式 ID、MD5 去重、删除、向量失败回滚。
- HybridRetriever：RRF 去重、零分过滤、空 BM25 回退。
- HybridRetriever cache：命中复用、过滤隔离和语料变更失效。
- QAService：来源、usage、会话持久化、无上下文不加载 LLM。
- SSE：事件契约、增量答案和完成后持久化。
- Office：DOCX/PPTX/XLSX 元数据、表格 Markdown 与完整行切分。
- Response：Trace ID 一致性。
- VectorStore：模型异常透传、删除回滚不加载 Embedding。
- Retrieval：过滤一致性、分数/排名、加权 RRF、精排候选裁剪。
- Evaluator：HitRate/Recall/MRR/nDCG、延迟与 Bad Case 报告。
- Filter resolution：无效 ID 降级、有效交集、显式空范围和 LLM 前置短路。
- Frontend：请求范围构造、过滤提示、双路由 SSR 和生产构建。

命令：

```powershell
pytest
pytest --cov=backend --cov-report=term-missing
python test_env.py
cd frontend
npm test
```

真实 LLM/Embedding/Chroma 验证属于手工 smoke test，不进入默认单元测试。

## 10. 目录结构

```text
backend/
├── api/
│   ├── chat.py
│   ├── document.py
│   └── knowledge_base.py
├── chains/
│   └── qa_chain.py
├── core/
│   ├── config.py
│   ├── deps.py
│   ├── exceptions.py
│   ├── llm.py
│   ├── logger.py
│   ├── metrics.py
│   └── response.py
├── document_processor/
│   ├── loaders/
│   ├── splitters/
│   └── processor.py
├── evaluator/
│   └── retrieval_evaluator.py
├── models/
├── retriever/
├── services/
├── storage/
│   └── metadata_store.py
└── vectorstore/
    └── chroma_store.py
data/
├── uploads/
├── chroma_db/
├── models/
│   └── huggingface/
└── sqlite/
scripts/
├── migrate_legacy_chroma.py
├── export_evaluation_chunks.py
└── evaluate_retrieval.py
evaluation/
├── golden.example.jsonl
└── reports/
tests/
frontend/
├── app/
│   ├── documents/
│   ├── layout.tsx
│   └── page.tsx
├── components/
├── lib/
├── public/
└── tests/
```

## 11. 路线图与完成定义

### Phase 1：可复现 MVP

已完成：

- 依赖可安装且 `pip check` 通过。
- 新环境可启动 `/health`，不提前加载模型。
- TXT/PDF 上传、列表、问答、删除端到端通过。
- 重启后文档列表、会话和 BM25 恢复。
- 默认 pytest 全绿。

### Phase 2：检索质量

已完成工程能力：

- JSONL 黄金集与分块导出工具。
- Dense、Hybrid、Hybrid+Rerank 对比报告。
- doc_id/file_type 双路一致过滤。
- 检索分数、排名、耗时和 Bad Case。
- 单机 CPU 默认关闭 Reranker；真实黄金集可用于后续调整开关与权重。

### Phase 3：交互体验

已完成：

- SSE 流式问答协议和明确阶段状态。
- 可取消请求和客户端断开处理。
- 检索结果缓存及文档变更失效。
- 会话自动标题、分页列表与手动重命名。

### Phase 4：文档能力

已完成：

- Word/PPT/Excel Loader。
- Office 表格结构保留和完整行分块。
- 近重复上下文压缩、来源多样性优先和单文档回退补足。

待评估：

- 扫描 PDF OCR。
- 语义分块和父子分块。
- HyDE 和意图分类，必须由评估数据驱动启用。

### Phase 5：评估与运维

- 已完成当前进程的请求、问答、流、缓存、引用和上下文压缩指标。
- 已完成跨重启匿名问答质量审计、引用覆盖率及前端展示。
- 已完成 SQLite、Chroma 和原始文件的只读一致性检查。
- RAGAS 集成、评估集版本化。
- Prometheus/OpenTelemetry、Token 成本和跨进程监控。
- 重建索引、数据校验和备份恢复命令。

### Phase 6：前端

已完成：

- Next.js 对话、引用、检索解释和文档管理界面。
- 文档/类型多选、上传进度、批量删除、失败 Trace ID 与响应式抽屉。
- SSE 实时状态、增量回答、停止生成与后端会话分页列表。
- 对话、文档表、上传队列、来源和候选均有独立滚动边界。
- 运行/质量/一致性指标弹窗；后端新增聚合统计时须同步设计前端展示。
