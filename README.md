# Personal Knowledge Base QA System

一个面向个人资料的中文 RAG 问答后端。当前版本聚焦“可复现的基础 MVP”：
PDF/TXT/Markdown 入库、Chroma + BM25 混合检索、带来源问答、SQLite 元数据与会话
持久化。

> 当前版本：`0.2.0`。后端 Phase 1 已进入闭环验证阶段；SSE、缓存、Office 文档、
RAGAS 和前端仍在后续路线图中。

## 当前能力

- FastAPI REST API、统一响应、标准 HTTP 状态码和全链路 Trace ID。
- PDF、TXT、Markdown 上传，流式落盘限制文件大小，不整文件读入内存。
- 中文递归字符分块，稳定的 `doc_id / chunk_id / vector_id` 映射。
- BGE-M3 Embedding + ChromaDB 持久化稠密检索。
- Jieba + BM25 稀疏检索、RRF 融合；BGE Reranker 可通过配置开启。
- 基于上下文的回答、来源文件/页码返回和 Token 用量统计。
- SQLite 持久化文档、分块映射、会话与消息；重启自动恢复 BM25。
- 上传 MD5 去重、入库失败补偿回滚、文档删除同步清理向量与索引。
- 不加载大模型即可完成应用启动、文档列表、统计和健康检查。

当前不支持：扫描版 PDF OCR、Word/PPT/Excel、语义分块、SSE 流式回答、缓存、
用户权限、RAGAS 评估和前端页面。

## 架构概览

```mermaid
flowchart LR
    Client[客户端] --> API[FastAPI API]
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

详细设计、数据流和一致性策略见 [ARCHITECTURE.md](ARCHITECTURE.md)。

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

`requirements-optional.txt` 只包含尚未接入主流程的 Office 解析、RAGAS、SSE 等
后续功能依赖，不应作为 Phase 1 的基础安装项。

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

首次入库/检索会下载 Embedding 模型。Reranker 默认关闭，需要时设置：

```dotenv
RERANKER_ENABLED=true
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

```powershell
python run.py
```

- Swagger UI：<http://localhost:8000/docs>
- 健康检查：<http://localhost:8000/health>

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
| `GET` | `/api/v1/chat/history/{session_id}` | 获取会话历史 |
| `DELETE` | `/api/v1/chat/history/{session_id}` | 删除会话历史 |
| `GET` | `/api/v1/kb/stats` | SQLite/Chroma 数量统计 |

问答示例：

```json
{
  "query": "这份资料的核心结论是什么？",
  "session_id": null,
  "stream": false
}
```

`stream=true` 在 Phase 1 会返回参数错误，避免客户端误以为已经启用流式传输。

## 数据与旧版本迁移

```text
data/
├── uploads/                 # 原始文件
├── chroma_db/               # Chroma 向量数据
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
```

测试不依赖真实 LLM、Embedding 下载或生产 Chroma 数据，覆盖：

- SQLite 文档/分块/会话生命周期。
- 上传 ID 映射、MD5 去重、删除和失败回滚。
- BM25 + 稠密检索融合与零分过滤。
- 问答来源、Token 用量和无上下文短路。
- Trace ID 一致性。

## 项目结构

```text
backend/
├── api/                    # HTTP 路由与线程池边界
├── chains/                 # 问题改写、Prompt 和答案生成
├── core/                   # 配置、依赖工厂、日志、异常、响应
├── document_processor/     # Loader 与 Splitter
├── models/                 # Pydantic API/领域模型
├── retriever/              # BM25、RRF、Reranker
├── services/               # 文档和问答业务编排
├── storage/                # SQLite 元数据仓储
└── vectorstore/            # ChromaDB 封装
scripts/                    # 运维/迁移脚本
tests/                      # 自动化测试
frontend/                   # Phase 6，当前为空
```

## 开发路线图

| 阶段 | 状态 | 内容 |
|---|---|---|
| Phase 0 | 完成 | 项目骨架、配置、日志、异常与依赖基线 |
| Phase 1 | 开发完成，验证中 | 持久化 MVP、上传/检索/问答/删除闭环 |
| Phase 2 | 部分完成 | BM25、RRF 已接入；Reranker 可选，待效果评估 |
| Phase 3 | 部分完成 | 多轮会话已持久化；SSE 与缓存未开始 |
| Phase 4 | 未开始 | 语义分块、HyDE、Office 文档、上下文压缩 |
| Phase 5 | 未开始 | RAGAS、Bad Case、知识库质量评估 |
| Phase 6 | 未开始 | Next.js 前端 |

## 工程约定

- 新增功能必须同步更新 README、ARCHITECTURE 和测试。
- 不在模块导入阶段加载模型或执行外部网络请求。
- SQLite 是业务状态来源，BM25 是可重建派生数据，Chroma 是向量检索存储。
- 任何向量写入都必须使用稳定显式 ID，并具备失败补偿逻辑。
- `.env`、上传文件、数据库和日志不会提交到 Git；仅提交 `.env.example` 与
  数据目录的 `.gitkeep`。
