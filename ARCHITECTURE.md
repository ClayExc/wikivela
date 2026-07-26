# Personal Knowledge Base QA System — Architecture

> 文档版本：0.8
>
> 对应应用版本：0.8.0
>
> 最后更新：2026-07-26

本文描述当前已经实现的架构，并把后续设计明确标为路线图，避免把规划误认为现状。

## 1. 目标与边界

系统面向单主机、多 Worker、单租户的个人知识库，核心目标是：

1. 将 PDF、TXT、Markdown 和现代 Office 文档解析、分块并可靠写入知识库。
2. 通过稠密向量和 BM25 混合检索回答问题。
3. 返回可追溯的来源文件和页码。
4. 让文档、分块映射和会话在服务重启后仍可恢复。
5. 模型不可用时，健康检查和知识库管理仍能启动。
6. 让检索质量可过滤、可解释、可离线度量。
7. 用本地 Web 工作台降低资料选择、来源核查和文档维护成本。
8. 通过 SSE、缓存和运行指标改善等待体验与本地排障效率。
9. 用 Redis 协调缓存、文档变更和全局并发，并在故障时安全降级。
10. 用存活/就绪探针、多 Worker 与 Sentinel 编排降低单进程/单 Redis 故障影响。
11. 作为可发现、可委派且可幂等重试的知识库 Subagent 接入多 Agent 编排平台。

当前明确不包含：

- 用户、租户、权限和配额。
- 图片/音频等多模态检索（扫描 PDF OCR 已实现）。
- 旧版 DOC/PPT/XLS，以及带宏或加密 Office 文档。
- 跨主机共享 SQLite、本地 Chroma 和原文件的数据面高可用。
- 分布式任务队列、鉴权/限额和托管式可观测平台。
- 在线 RAGAS 自动评估与生产级前端部署。

## 2. 系统上下文

```mermaid
flowchart TD
    User[用户] --> UI[Next.js 本地工作台]
    UI -->|REST / SSE / multipart| API[FastAPI]
    UI --> Local[(浏览器 LocalStorage)]
    Client[其他客户端] -->|REST multipart/json| API
    Orchestrator[多 Agent 编排平台] -->|A2A HTTP+JSON| AgentAPI[Subagent 适配层]
    AgentAPI --> Services
    API --> Services[业务服务]
    Services --> Processor[文档处理]
    Services --> Retrieval[混合检索]
    Services --> Chains[问答链]
    Services --> SQLite[(SQLite)]
    Services --> Files[(原始文件)]
    Services --> Redis[(Redis)]
    Processor --> Chroma[(ChromaDB)]
    Retrieval --> Chroma
    Retrieval --> BM25[内存 BM25]
    Chains --> LLM[OpenAI 兼容 LLM]
    SQLite -->|启动恢复| BM25
    Redis -->|两级缓存 / 版本 / 锁 / 并发令牌| Retrieval
```

### 存储职责

| 存储 | 权威数据 | 可重建 |
|---|---|---|
| SQLite | 文档状态、分块内容、vector ID、会话和消息 | 否 |
| ChromaDB | Embedding 向量和检索元数据 | 可从原文件重新入库 |
| 文件系统 | 用户上传的原始文件 | 否 |
| 内存 BM25 | 稀疏检索索引 | 是，从 SQLite chunks 重建 |
| Redis | 检索缓存、语料版本、锁、全局并发令牌 | 是，可安全丢弃 |

SQLite 是业务元数据的 Source of Truth。Chroma 不承担文档列表和会话管理。
Redis 只协调可重建状态，断连时默认 fail-open（失败开放）并进入短时熔断；配置为
required 且 fail-open=false 时才阻断就绪状态和业务请求。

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
- `backend/api/agent.py`

### Frontend 层

`frontend/` 使用 Next.js App Router 和 TypeScript，负责用户交互与 API 状态，不复制
后端业务规则：

- `/`：左侧资料多选、中间问答、右侧来源与检索解释；移动端侧栏变为可访问抽屉。
- `/documents`：上传、状态展示、文档多选、批量删除和“用于新对话”。
- TanStack Query 缓存文档、会话和统计；统一客户端解析 JSON 与 SSE、业务码和 Trace ID。
- 会话列表和标题来自后端 SQLite；浏览器只保存当前会话、轻量回退索引和待带入文档 ID。
- “全部资料”不发送 `filters`，指定范围只使用文档列表接口返回的真实 `doc_id`。
- 页头运行状态面板每 10 秒刷新聚合指标，不展示问题、文档内容或会话 ID。
- 基础设施区域同步展示 Redis 拓扑/降级状态、Worker ID、本机/全局并发上限；
  Token 估算记录会与精确 usage 区分。

### Service 层

`DocumentService` 协调文件、解析、Chroma、SQLite、BM25 和文档分布式锁；
`QAService` 协调历史、Retriever、QA Chain、消息持久化和两级并发保护。
`AgentService` 把 A2A Message（消息）转换为 `ChatRequest`，并把回答包装为
Task/Artifact（任务/产物）；`messageId` 通过本地缓存与 Redis 做幂等复用。
`RedisCoordinator` 统一封装 Standalone、Sentinel、Cluster、连接池、熔断与降级。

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
- `SemanticParentChildSplitter` 可选复用 BGE-M3 句向量寻找语义边界。小型子块参与
  检索，元数据保留稳定 `parent_id` 与受长度限制的父级正文；命中后可去重并扩展
  父级上下文。

PDF 先读取文本层。启用 OCR 后，低于字符阈值的页面由 PyMuPDF 渲染，再交给
RapidOCR 在本机 CPU 识别；可搜索 PDF 不会重复 OCR。OCR 依赖延迟导入，默认路径
不会加载识别模型。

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
    Choice -->|是| Rerank[BGE CrossEncoder + 时间预算]
    Rerank --> Top5
    Rerank -->|超时 / 失败| Fallback[保留 RRF 顺序]
    Fallback --> Top5
```

检索约束：

- BM25 零分结果直接过滤。
- RRF 优先用 `chunk_id` 去重，历史数据回退到内容 SHA-256。
- Dense 保留距离，BM25/RRF/Reranker 保留分数和各自排名。
- 文档/类型过滤先由 SQLite 解析为 doc_id 白名单，再同时作用于两路召回。
- Reranker 是否启用由环境配置决定；当前全功能模板开启。
- 启用 Reranker 时只处理融合 Top 20，最终返回 Top 5。
- Reranker 使用独立单线程；超过预算或加载失败时 fail-open（失败开放）到
  Hybrid，并打开短时熔断，防止相同请求继续排队占满 CPU。
- 精排降级结果不写入 `hybrid_rerank` 缓存，熔断恢复后仍可重新尝试。
- 服务启动只恢复 BM25，不加载 Embedding 或 Reranker。
- 查询、模式、过滤白名单、检索参数和 Redis 语料版本共同组成缓存键。
- 一级缓存采用进程内 TTL + 有限 LRU，二级缓存写入 Redis；上传/删除原子提升
  语料版本，其他 Worker 在下次检索前从 SQLite 重建 BM25。
- Prompt 前使用字符 n-gram 去除高度重叠分块，并优先选择不同 doc_id；若知识库
  只有单篇长文档，再按原排名补足，避免为了多样性损失上下文。

### Chain 层

QA Chain 包含：

1. 有历史时将最新问题改写为独立问题。
2. 用确定性规则识别事实、总结、比较、推理或日常对话意图。
3. 显式启用时生成 HyDE（假设文档嵌入）补充文本，与原问题一起检索。
4. 调用 HybridRetriever。
5. 无上下文时直接返回固定答案，不调用回答 LLM。
6. 将分块按稳定编号写入 Prompt。
7. 调用 ChatModel，解析答案和 Token usage。
8. 自定义网关流式调用显式请求 usage；网关缺失时按实际问题、历史、上下文和回答
   进行本地估算并标记 `estimated=true`，服务启动时回填历史零值审计。

查询规划只在调试响应中公开意图、是否改写和是否使用 HyDE；假设正文不会返回前端。
HyDE 失败会退回原查询，默认关闭且不会改变已验收链路。

引用仍是“检索分块编号 + 来源列表”，但生成 Prompt 会声明合法编号上限，流式和
非流式出口都会移除越界数字引用。该校验保证编号存在，不等价于句子级事实对齐。

## 4. 启动与依赖生命周期

`core/deps.py` 使用 `lru_cache` 管理进程内单例：

```text
MetadataStore       启动初始化 schema
RedisCoordinator    启动探测，客户端和连接池延迟创建
HybridRetriever     启动从 SQLite 恢复 BM25
RetrievalCache      首次检索写入进程 LRU 与 Redis，语料变化时按版本失效
DocumentProcessor   首次依赖时创建，轻量
VectorStoreManager  轻量创建
Embedding           首次向量操作时加载
LLM                 首次需要生成答案时创建
Reranker            配置开启且首次精排时加载
AgentService         首次 A2A 调用时创建，复用 QAService 与 Redis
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
- `user_version=5`；旧库启动时幂等增加会话标题、质量/成本与 Token 估算标记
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
- `RedisHealth`
- `InfrastructureStats`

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
    participant R as Redis

    C->>A: multipart upload
    A->>S: UploadFile.file
    S->>R: 获取同名上传锁
    S->>F: 分块写入 + 大小限制 + MD5
    S->>D: MD5 去重
    S->>D: INSERT processing
    S->>P: parse + split
    S->>S: 生成 doc/chunk/vector ID
    S->>V: add_documents(ids=chunk_ids)
    S->>D: chunks + status=ready
    S->>B: rebuild
    S->>R: 提升语料版本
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
6. 获取本 Worker 信号量与 Redis 全局并发令牌。
7. 检查 Redis 语料版本，必要时从 SQLite 重建 BM25。
8. 依次查询进程 LRU、Redis 二级缓存；未命中时并行执行 Chroma/BM25 统一
   白名单检索并加权 RRF 融合。
9. 可选对候选池执行 Rerank；超过时间预算则记录降级并继续使用融合顺序。
10. 无上下文直接返回固定答案；有上下文则调用 LLM，解析/补全 usage 和来源。
11. 按需返回不含分块全文的检索调试数据，调试条件使用实际生效范围。
12. 成功后原子写入 user/assistant 两条消息，并释放并发令牌。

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
| GET | `/api/v1/kb/operational-stats` | 已实现，跨重启请求/Token/成本 |
| GET | `/api/v1/kb/infrastructure` | 已实现，Redis/Worker/并发状态 |
| GET | `/api/v1/kb/integrity` | 已实现，只读一致性检查 |
| GET | `/.well-known/agent-card.json` | 已实现，A2A 能力发现 |
| POST | `/a2a/message:send` | 已实现，A2A 1.0 同步文本任务 |
| GET | `/a2a/tasks/{task_id}` | 已实现，查询 TTL 内完成任务 |
| GET | `/health/live` | 已实现，存活探针 |
| GET | `/health/ready` | 已实现，就绪探针 |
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
| Redis 等必需基础设施不可用 | 503 | 50301 |
| 本机或全局问答并发已满 | 503 | 50302 |

响应头和响应体使用同一个 Trace ID。未知异常不会把内部错误细节返回客户端。

`ChatRequest.filters` 支持 `doc_ids` 和 `file_types`；字段内为 OR，字段间为 AND。
`debug_retrieval` 默认关闭，开启后返回实际检索 query、模式、阶段耗时与候选分数。
不存在/非 ready 的 doc_id 被忽略后，如果文件类型仍有效，则成功响应增加
`filter_notice`，并输出结构化 WARNING。仅无效 ID、类型无文档、或有效 ID 与类型
交集为空时返回 `40001`；过滤校验早于历史加载和问题改写。

A2A 端点不使用业务 API 的成功信封，而是返回 `application/a2a+json` 的
Task/Artifact。Agent Card 声明 HTTP+JSON 1.0、`text/plain` 输入输出以及
`urn:kbqa:retrieval-options:v1` 可选过滤扩展；流式、Push Notification 和活动
任务取消尚未实现，因此能力位保持 `false`。`contextId` 映射会话，
`messageId` 用于跨 Worker 幂等重试。

## 8. 并发与性能

- FastAPI 路由是 async，所有同步重任务通过 Starlette 线程池运行。
- 稠密和 BM25 检索使用独立双线程并行召回。
- SQLite 每次操作使用短连接、WAL 和 30 秒 busy timeout。
- `run_production.py` 按配置启动多个 Uvicorn Worker，并设置连接并发上限、backlog、
  Keep-Alive 和优雅关闭时间。
- Redis 使用连接池；不可用时进入短时熔断，默认降级到进程内能力，避免每个请求
  重复等待连接超时。
- 问答先获取每 Worker `BoundedSemaphore`，再获取 Redis ZSET（有序集合）原子
  全局令牌；等待超时返回 503，SSE 断连通过生成器 `finally` 自动释放。
- 上传按文件名哈希、删除按 doc_id 获取 Redis 锁，避免不同 Worker 重复修改资源。
- BM25 重建期间通过 `RLock` 保护文档快照。
- 上传按 1 MiB 块写入，超出上限立即终止。
- 模型采用延迟加载，首个向量请求和首个精排请求仍有冷启动成本。
- Reranker 候选池默认限制为 20，并由独立线程、时间预算和熔断保护；CPU 无法
  在预算内完成时自动使用 Hybrid，前端展示累计降级和超时次数。
- SSE 的同步 LLM 生成器逐次在线程池取值；客户端断开时关闭生成器并记录取消。
- 前端以同步写入的 AbortController 阻止同一帧重复提交，并在 SSE 长时间没有
  事件时主动取消，避免界面永久停留在“正在检索”。
- Subagent 的任务执行复用现有本机/全局问答背压，任务结果按 TTL 缓存；
  重复 `messageId` 不会再次调用检索或 LLM。
- 实时指标使用有限 1000 条延迟窗口计算平均值和 P95，服务重启后清零。
- 请求数与耗时按 UTC 日期 UPSERT 到 SQLite，可被多个进程安全累计并按配置保留。
- 问答审计保存 Token、查询意图、HyDE 标记及按配置单价估算的成本，不保存正文。
- `/metrics` 输出 Prometheus 0.0.4 文本，前端运行面板同时显示实时和跨重启指标。

多 Worker 各自保留 BM25 与一级 LRU；Redis 语料版本使文档变更在下一次查询前同步，
二级缓存则跨进程复用候选。SQLite/本地 Chroma/原文件仍绑定单主机，所以这不是跨
主机数据面高可用；真正水平扩容需迁移权威元数据、对象和向量存储。

### 当前三高拓扑与故障语义

```mermaid
flowchart LR
    C[客户端] --> U[Uvicorn 多 Worker 监听端口]
    U --> W1[Worker 1]
    U --> W2[Worker 2]
    W1 --> D[(SQLite / Chroma / 原文件)]
    W2 --> D
    W1 --> S[Redis Sentinel / Standalone]
    W2 --> S
    S --> RC[(Redis 缓存与协调状态)]
```

- 高性能：Dense/BM25 并行、两级检索缓存、连接池、候选裁剪和上下文压缩。
- 高并发：Uvicorn 多 Worker、HTTP backlog/并发上限、单 Worker 信号量和 Redis
  全局令牌组成四层背压。
- 高可用：Worker 异常由 Uvicorn 进程管理器隔离；Redis 可用 Sentinel 自动发现
  新主节点，不可用时按策略降级或阻断；`/health/live` 只判断进程存活，
  `/health/ready` 同时校验 SQLite、Chroma 数量一致性和必需 Redis。
- Redis 中没有不可重建业务数据；它恢复后缓存自然重新填充，语料版本从 1 开始
  原子递增。

## 9. 测试策略

自动化测试不依赖真实模型、外部 API 或生产数据：

- MetadataStore：schema、级联删除、重启恢复、历史截取。
- DocumentService：安全文件名、显式 ID、MD5 去重、删除、向量失败回滚。
- HybridRetriever：RRF 去重、零分过滤、空 BM25 回退。
- HybridRetriever cache：命中复用、过滤隔离和语料变更失效。
- QAService：来源、usage、会话持久化、无上下文不加载 LLM。
- SSE：事件契约、增量答案和完成后持久化。
- Office：DOCX/PPTX/XLSX 元数据、表格 Markdown 与完整行切分。
- PDF/OCR：扫描页回退与关闭时零初始化。
- Semantic splitting：语义边界、父子元数据和父级上下文去重扩展。
- Query planning：意图规则、HyDE 开关和调试信息隔离。
- Response：Trace ID 一致性。
- VectorStore：模型异常透传、删除回滚不加载 Embedding。
- Retrieval：过滤一致性、分数/排名、加权 RRF、精排候选裁剪。
- Retrieval protection：精排超时回退、熔断跳过和实际模式记录。
- Evaluator：HitRate/Recall/MRR/nDCG、延迟与 Bad Case 报告。
- Operations：评估集内容哈希、跨重启指标、Prometheus 和备份路径安全。
- Filter resolution：无效 ID 降级、有效交集、显式空范围和 LLM 前置短路。
- Frontend：请求范围构造、过滤提示、双路由 SSR 和生产构建。
- Frontend streaming：无事件超时、连接取消和重复提交保护。
- Subagent：Agent Card、协议版本、过滤扩展、任务查询和 messageId 幂等。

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
│   ├── qa_chain.py
│   └── query_planner.py
├── core/
│   ├── config.py
│   ├── deps.py
│   ├── exceptions.py
│   ├── llm.py
│   ├── logger.py
│   ├── metrics.py
│   ├── prometheus.py
│   └── response.py
├── document_processor/
│   ├── loaders/
│   ├── splitters/
│   └── processor.py
├── evaluator/
│   ├── retrieval_evaluator.py
│   └── ragas_evaluator.py
├── operations/
│   └── maintenance.py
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
├── kb_maintenance.py
├── migrate_legacy_chroma.py
├── export_evaluation_chunks.py
├── evaluate_retrieval.py
├── evaluate_ragas.py
└── version_evaluation_dataset.py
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
deploy/
└── redis-ha/
docker-compose.yml
run_production.py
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
- Reranker 可通过配置切换；全功能环境已开启，真实黄金集继续用于判断收益。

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
- 扫描 PDF 的可选本机 OCR。
- 复用现有 Embedding 的可选语义父子分块与父级上下文扩展。
- 确定性意图分类和可选 HyDE；当前本机全功能环境已启用高成本能力。

### Phase 5：评估与运维

- 已完成当前进程的请求、问答、流、缓存、引用和上下文压缩指标。
- 已完成跨重启匿名问答质量审计、引用覆盖率及前端展示。
- 已完成 SQLite、Chroma 和原始文件的只读一致性检查。
- 已完成 RAGAS 离线集成和带 SHA-256 的评估集版本清单。
- 已完成 Prometheus、Token 成本和 SQLite 跨进程累计监控。
- 已完成重建索引、数据校验、完整备份、校验和安全恢复命令。

### Phase 6：前端

已完成：

- Next.js 对话、引用、检索解释和文档管理界面。
- 文档/类型多选、上传进度、批量删除、失败 Trace ID 与响应式抽屉。
- SSE 实时状态、增量回答、停止生成与后端会话分页列表。
- 对话、文档表、上传队列、来源和候选均有独立滚动边界。
- 运行/质量/一致性指标弹窗；后端新增聚合统计时须同步设计前端展示。

### Phase 7：三高工程化与 Token 修复

已完成：

- 流式精确 usage 请求、本地 Token 回退估算、估算标记与历史零值回填。
- Redis 两级检索缓存、语料版本同步、文档分布式锁与全局并发令牌。
- Uvicorn 多 Worker、请求背压、熔断降级、存活/就绪探针。
- Redis 单实例开发编排与一主两从三 Sentinel 高可用演练。
- 前端同步展示 Token 估算来源、Redis/Worker/并发状态。

设计边界：

- Redis 高可用不能替代 SQLite、Chroma 和原文件的数据面高可用。
- 跨主机阶段应迁移到 PostgreSQL + 对象存储 + 服务化向量库，并把后台入库改为
  幂等任务队列；在此之前不宣称真正的多节点无状态部署。

### Phase 8：有界推理与多 Agent 兼容

已完成：

- Reranker 独立执行、超时降级、熔断和运行指标。
- 前端重复提交保护、流式无进展超时与清理。
- A2A Agent Card、HTTP+JSON 同步消息和任务查询。
- `messageId` 本地/Redis 幂等复用，`contextId` 多轮上下文映射。
- Subagent 运行指标同步展示在前端状态面板。

后续边界：

- 接入共享平台前增加网关鉴权、租户文档范围、配额和审计主体。
- 长任务改为持久化任务队列后，再声明 A2A 流式、订阅、取消与 Push
  Notification 能力。
- 需要完全协议一致性时引入官方 A2A SDK 的兼容性测试，避免手写模型随规范漂移。
├── cache/
│   └── redis_coordinator.py
