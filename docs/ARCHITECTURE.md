# WikiVela（维拉）架构设计（v0.1.0）

## 一、设计目标与灵感边界

WikiVela 定位为企业级智能知识库与业务助手平台。设计阶段从 WeKnora 的公开产品思路中提炼了三项核心启发，并以本人熟悉的 Python/FastAPI + React/TypeScript 技术栈完全独立实现：

1. **空间级治理与权限内建**：知识库空间（Space）与成员权限（RBAC）作为检索、历史、原文预览的唯一服务端前置约束，而非前端筛选条件。
2. **文档生命周期状态机**：明确区分业务生效时间（`effective_from` / `effective_to`）与索引处理状态（`queued -> parsing -> indexing -> ready | failed`），保留历次尝试任务（`ingestion_jobs`）支持安全重试与同库幂等去重。
3. **单一证据体支撑多类输出**：同一份已就绪且有权访问的条款同时支撑直接问答结论、原文行号溯源、结构化阈值核验与附出处材料清单。

同时，遵循《WikiVela 产品守则》“先写清楚单一实现，删除过度设计”的原则，主动砍除了旧个人项目中的 Redis 协调层、检索结果缓存、A2A Subagent 包装、HyDE、阻塞型 CPU Reranker、单体 1200 行 SQLite 存储类与前端页头 5 组运维轮询。

## 二、分层与数据流

```mermaid
flowchart LR
    UI["React + TypeScript 工作台 (3100)"] --> API["FastAPI 路由层 (8100)"]
    API --> AUTH["AuthService / SpaceService"]
    API --> DOC["DocumentService"]
    API --> QA["QAService (统一流式/同步主干)"]

    DOC --> PARSE["Markdown 条款解析 + 通用规则提取"]
    DOC --> EMB["EmbeddingProvider (ngram_cosine / 可选神经向量)"]
    DOC --> DB[("SQLite WAL\n文档/版本/任务/分块向量/规则/权限/会话/审计")]

    QA --> VER["VersionResolver\n(业务生效日 × 索引就绪态分离)"]
    QA --> RET["HybridRetriever\n(白名单先过滤 → BM25 + 向量 + RRF)"]
    QA --> EVAL["RuleEvaluator\n(通用阈值比较 / 冲突检测 / 材料清单)"]
    QA --> LLM["可选 OpenAI 兼容 LLM\n(未配置时诚实标为检索预览)"]
    QA --> DB
```

## 三、关键安全与一致性不变量

1. **先授权、再定版本、最后召回**：`QAService._prepare_plan` 每次请求实时查询 `kb_memberships`，拒绝未授权 `kb_id`（`403`）；按 `apply_date` 与 `index_status='ready'` 过滤出白名单 `version_id`，仅将白名单分块送入 BM25 与向量计算。
2. **零检索缓存 + 会话引用实时复核**：首版不缓存检索结果。每次重开会话（`GET /api/v1/sessions/{id}`）和追问时，逐条核验 `message_citations` 中每个 `kb_id` 与版本当前状态；只要失去任一引用权限，整条历史助手消息隐藏（`redacted=true`）且不进入追问上下文。
3. **单事务原子切换索引**：文档解析、规则提取与向量编码完成后，在单个 SQLite 事务内清除旧分块、写入新分块/向量/规则并切换 `index_status='ready'`。唯一部分索引 `idx_versions_kb_sha_ready(kb_id, content_sha256) WHERE index_status='ready'` 保障同库幂等去重且跨空间零探测泄露。
4. **失败版本不冒充生效，旧版不冒充现行**：`version_resolver.py` 在发现目标 `apply_date` 被 `failed`/`parsing` 新版本覆盖或阻断时，输出 `version_unavailable`，严禁回退至已失效旧版本。
5. **通用规则与业务样本完全解耦**：`rule_extractor.py` 与 `rule_evaluator.py` 仅识别通用的中文阈值句式、条件表格和清单列表，所有金额、日期、结论和清单均来自入库文档本身，管理端可逐条复核或停用。
