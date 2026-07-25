# Personal Knowledge Base QA System — Architecture

> 文档版本：0.2
>
> 对应应用版本：0.2.0
>
> 最后更新：2026-07-25

本文描述当前已经实现的架构，并把后续设计明确标为路线图，避免把规划误认为现状。

## 1. 目标与边界

系统面向单机/单租户的个人知识库，核心目标是：

1. 将 PDF、TXT、Markdown 解析、分块并可靠写入知识库。
2. 通过稠密向量和 BM25 混合检索回答问题。
3. 返回可追溯的来源文件和页码。
4. 让文档、分块映射和会话在服务重启后仍可恢复。
5. 模型不可用时，健康检查和知识库管理仍能启动。

当前明确不包含：

- 用户、租户、权限和配额。
- OCR 及图片/音频等多模态检索。
- Word、PPT、Excel Loader。
- SSE 流式输出和查询缓存。
- 分布式任务队列、水平扩容和高可用部署。
- RAGAS 自动评估与前端。

## 2. 系统上下文

```mermaid
flowchart TD
    User[用户/客户端] -->|REST multipart/json| API[FastAPI]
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
API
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

当前 Splitter：

- `RecursiveChineseSplitter`
- 优先级：段落 → 换行 → 中文句号/问号/分号/逗号 → 空格 → 字符

### Retrieval 层

一次查询并行执行：

```mermaid
flowchart LR
    Q[Query] --> Dense[Chroma Top 20]
    Q --> Sparse[BM25 Top 20]
    Dense --> RRF[RRF 融合]
    Sparse --> RRF
    RRF --> Choice{Reranker 开启?}
    Choice -->|否| Top5[融合 Top 5]
    Choice -->|是| Rerank[BGE CrossEncoder]
    Rerank --> Top5
```

检索约束：

- BM25 零分结果直接过滤。
- RRF 优先用 `chunk_id` 去重，历史数据回退到内容 SHA-256。
- Reranker 默认关闭，避免不可见的首次加载延迟。
- 服务启动只恢复 BM25，不加载 Embedding 或 Reranker。

### Chain 层

QA Chain 包含：

1. 有历史时将最新问题改写为独立问题。
2. 调用 HybridRetriever。
3. 无上下文时直接返回固定答案，不调用 LLM。
4. 将分块按稳定编号写入 Prompt。
5. 调用 ChatModel，解析答案和 Token usage。

当前引用能力是“检索分块编号 + 来源列表”，还不是句子级事实对齐。

## 4. 启动与依赖生命周期

`core/deps.py` 使用 `lru_cache` 管理进程内单例：

```text
MetadataStore       启动初始化 schema
HybridRetriever     启动从 SQLite 恢复 BM25
DocumentProcessor   首次依赖时创建，轻量
VectorStoreManager  轻量创建
Embedding           首次向量操作时加载
LLM                 首次需要生成答案时创建
Reranker            配置开启且首次精排时加载
```

这保证以下接口不依赖模型下载或 LLM API：

- `/health`
- 文档列表
- 会话历史
- SQLite 统计

## 5. 数据模型

### SQLite schema

```mermaid
erDiagram
    DOCUMENTS ||--o{ CHUNKS : contains
    SESSIONS ||--o{ MESSAGES : contains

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
```

数据库启用：

- `PRAGMA foreign_keys = ON`
- WAL journal
- 文档 MD5 条件唯一索引
- chunk 的 doc_id 索引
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

1. 从 SQLite 读取最近 `max_history_turns * 2` 条消息。
2. 有历史时调用 LLM 改写问题。
3. 并行执行 Chroma/BM25 检索并 RRF 融合。
4. 可选 Rerank。
5. 无上下文直接返回固定答案。
6. 有上下文则调用 LLM，解析 usage 和来源。
7. 成功后原子写入 user/assistant 两条消息。

## 7. API 与错误语义

### 路由

| 方法 | 路径 | 状态 |
|---|---|---|
| POST | `/api/v1/document/upload` | 已实现 |
| GET | `/api/v1/document/list` | 已实现 |
| DELETE | `/api/v1/document/{doc_id}` | 已实现 |
| POST | `/api/v1/chat` | 已实现，非流式 |
| GET | `/api/v1/chat/history/{session_id}` | 已实现 |
| DELETE | `/api/v1/chat/history/{session_id}` | 已实现 |
| GET | `/api/v1/kb/stats` | 已实现 |
| POST | `/api/v1/chat/stream` | 规划中 |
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

响应头和响应体使用同一个 Trace ID。未知异常不会把内部错误细节返回客户端。

## 8. 并发与性能

- FastAPI 路由是 async，所有同步重任务通过 Starlette 线程池运行。
- 稠密和 BM25 检索使用独立双线程并行召回。
- SQLite 每次操作使用短连接、WAL 和 30 秒 busy timeout。
- BM25 重建期间通过 `RLock` 保护文档快照。
- 上传按 1 MiB 块写入，超出上限立即终止。
- 模型采用延迟加载，首个向量请求和首个精排请求仍有冷启动成本。

Phase 1 仍以单进程为目标。多 worker 会拥有多个 BM25 副本，文档更新无法主动广播；
进入水平扩容前需要引入索引版本/事件通知或把稀疏检索迁移到独立服务。

## 9. 测试策略

自动化测试不依赖真实模型、外部 API 或生产数据：

- MetadataStore：schema、级联删除、重启恢复、历史截取。
- DocumentService：安全文件名、显式 ID、MD5 去重、删除、向量失败回滚。
- HybridRetriever：RRF 去重、零分过滤、空 BM25 回退。
- QAService：来源、usage、会话持久化、无上下文不加载 LLM。
- Response：Trace ID 一致性。

命令：

```powershell
pytest
pytest --cov=backend --cov-report=term-missing
python test_env.py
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
│   └── response.py
├── document_processor/
│   ├── loaders/
│   ├── splitters/
│   └── processor.py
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
└── sqlite/
scripts/
└── migrate_legacy_chroma.py
tests/
```

## 11. 路线图与完成定义

### Phase 1：可复现 MVP

当前实现完成，待全部环境与 smoke test 通过后关闭：

- 依赖可安装且 `pip check` 通过。
- 新环境可启动 `/health`，不提前加载模型。
- TXT/PDF 上传、列表、问答、删除端到端通过。
- 重启后文档列表、会话和 BM25 恢复。
- 默认 pytest 全绿。

### Phase 2：检索质量

- 建立小型黄金测试集。
- 对比 dense-only、RRF、Rerank。
- 支持按 doc_id/file_type 元数据过滤。
- 记录检索分数和 Bad Case。
- 决定 Reranker 默认开关和部署规格。

### Phase 3：交互体验

- SSE 流式问答协议。
- 可取消请求和客户端断开处理。
- 查询/Embedding 缓存及文档变更失效。
- 会话标题、分页与生命周期策略。

### Phase 4：文档能力

- Word/PPT/Excel Loader。
- OCR 与表格结构保留。
- 语义分块、父子分块、上下文压缩。
- HyDE 和意图分类，必须由评估数据驱动启用。

### Phase 5：评估与运维

- RAGAS 集成、评估集版本化。
- 指标、延迟和 Token 成本监控。
- 重建索引、数据校验和备份恢复命令。

### Phase 6：前端

- Next.js 对话、引用和文档管理界面。
- 流式状态、失败重试和上传进度。
