<p align="center">
  <img src="./docs/workspace-images/wikivela-ink-blue.png" width="100%" alt="WikiVela 维拉 · 企业知识库与智能问答平台">
</p>

<p align="center">
  <strong>面向团队与企业的私有化智能知识库、团队 Wiki 与业务助手平台</strong>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Version-v0.7.0-233d70" alt="Version v0.7.0">
  <img src="https://img.shields.io/badge/Python-3.11+-3776ab" alt="Python 3.11+">
  <img src="https://img.shields.io/badge/Frontend-React%2019%20%2B%20TypeScript-1f6feb" alt="React 19 + TypeScript">
  <img src="https://img.shields.io/badge/Backend-FastAPI%20%2B%20SQLite%20WAL-0f766e" alt="FastAPI + SQLite WAL">
</p>

<p align="center">
  <a href="#项目简介">项目简介</a> ·
  <a href="#核心特性">核心特性</a> ·
  <a href="#界面预览">界面预览</a> ·
  <a href="#架构设计">架构设计</a> ·
  <a href="#快速开始">快速开始</a> ·
  <a href="#模型接入与数据源">模型接入与数据源</a> ·
  <a href="#实测性能与容量边界">实测性能与容量边界</a> ·
  <a href="#开发测试与离线评测">开发与评测</a>
</p>

---

## 项目简介

**WikiVela（维拉）** 是一款支持私有化部署的企业级智能知识库与业务助手平台。平台将分散在本地文档、飞书、Confluence 和 GitLab 中的业务资料沉淀为受权限保护的结构化知识库，提供**严格溯源的混合检索问答**、**可协同演进的团队 Wiki**、**审批制 ReAct 业务助手（含 MCP 工具接入）**以及**企业级身份与安全治理**能力。

与仅依赖提示词拼接的问答原型不同，WikiVela 坚持四项核心工程原则：

- **先授权后检索**：所有检索、问答、Wiki、业务助手与外部渠道均在服务端按用户角色与文档生效日期严格过滤白名单，从查询源头隔绝越权泄露。
- **可核验、不伪造**：未接入大模型时诚实运行于「检索预览」模式并直接呈现原文片段；接入模型后强制按文档版本归并引用，点击编号即可并排阅读原文出处。
- **写操作强审批与密钥隔离**：业务助手触发文档或 Wiki 写入必须经过人工确认；所有外部数据源、SSO 与机器人密钥仅通过环境变量别名挂载，数据库不落盘明文密钥。
- **轻量单机起步，边界透明**：默认零外部中间件即可在单机启动运行，同时提供版本化数据库迁移、实测压测数据与清晰的容量升级触发线。

---

## 核心特性

### 1. 多格式工业解析与异步批量入库
- **8 类企业文档格式**：原生支持 Markdown (`.md`)、纯文本 (`.txt`)、文字型 PDF (`.pdf`)、Word (`.docx`)、Excel (`.xlsx`，多工作表表头保真 Markdown 表格与行范围定位)、PowerPoint (`.pptx`，逐页正文、嵌入表格与演讲者备注)、CSV (`.csv`，UTF-8/BOM/GB18030 自动探测) 与 HTML (`.html/.htm`，剔除脚本样式语义抽取)。
- **扫描件 PDF 外部 OCR 钩子**：配置 `WIKIVELA_OCR_ENDPOINT` 后自动转交外部 OCR 服务识别并保留页码定位；未配置时保持安全拒收，绝不写入空白索引。
- **非阻塞异步入库队列**：企业批量上传接口（`202 Accepted`）支持大文件队列化解析与逐文件状态追踪，单文件失败互不拖垮，并支持单条失败项原地重试。

### 2. 先授权过滤的混合检索与可信溯源
- **BM25 + 向量余弦 + 加权 RRF 融合**：结合中文 `jieba` 分词（保留完整制度文号与条款编号）与向量语义召回，按单文档多样性控制避免单一长文刷屏。
- **Epoch 强一致检索缓存**：基于 SQLite 触发器维护 `chunk_cache_epoch`，结合 `version_id` 分块缓存、65,536 分词缓存与 BLAS 向量矩阵乘，在保证任意数据改动即时生效的前提下显著压低并发检索延迟。
- **全链路溯源与检索检查**：流式展示 Markdown 表格与代码块，点击 `[1]` 引用编号即在侧栏高亮原文行号/页码/工作表行范围；管理者可通过「检索检查」与「分块预览」直观排查召回排序与向量兼容性。

### 3. 团队 Wiki 与自动整理
- **结构化沉淀与来源联动**：支持从同库文档段落手工编纂或基于模型生成 Wiki 草稿，并将高质量问答一键保存为团队文档或 Wiki 页面；关联源文档更新时自动标记待复核。
- **自动整理与人工保护**：支持按标签归组或按内容相似度自动发现专题草稿，已手工编辑的主题受保护不被覆盖；内置修订历史对比、一键恢复与 409 并发冲突草稿保护。

### 4. ReAct 业务助手与 MCP 工具生态
- **多步推理与可视化轨迹**：支持为不同业务场景配置专属助手（绑定知识库范围与可用工具集），实时流式输出「思考 → 工具调用 → 观察结果 → 最终回答」。
- **内置工具 + MCP 协议接入**：内置知识库检索、原文读取、Wiki 查询、制度规则核对及审批制草稿写入；管理员可接入外部 HTTP MCP 服务，内置协议白名单、内网/元数据 SSRF 拦截与超时熔断。
- **高风险写入人工确认**：任何写操作均生成待审批动作卡片，必须由具备目标库管理权限的用户显式确认后才会落库。

### 5. 数据源中心、持久调度与企业渠道
- **增量同步与冲突策略**：统一管理飞书知识库、飞书云盘、Confluence Cloud 与 GitLab 数据源，支持预读（`dry-run`）、周期定时同步、本地修改保护与源端删除隔离策略，内置 HTTP `429 Retry-After` 与 `5xx` 退避重试。
- **持久任务队列与观测面板**：基于 SQLite 的持久化任务调度与重试机制，实时追踪同步任务、助手运行耗时、Token 用量与审计记录。
- **作用域 API Key 与真实企业渠道**：支持细粒度作用域、过期时间、撤销与限流的开放 API Key，网页嵌入组件，以及符合官方规范的**企业微信 `WXBizMsgCrypt`（AES-256-CBC + SHA1 + XML）**与**飞书事件订阅 2.0（AES-256-CBC + `url_verification`）**协议网关。

### 6. 企业身份治理与防篡改安全审计
- **OIDC / OAuth2 PKCE S256 单点登录**：内置一次性 `sso_states` 防重放与 JIT 自动建号；配置并启用后登录页自动展示企业 SSO 入口。
- **部门动态 RBAC 与组织架构同步**：配置「部门 → 知识库」映射后，新员工入职自动获权，员工转岗自动撤回旧部门独占权限并授予新部门权限，离职（`is_active=false`）瞬间吊销全部活跃会话与成员权限。
- **持久化限流与防篡改审计链**：滑动窗口限流落盘至 SQLite（跨重启一致）；关键治理与安全事件写入带前驱哈希的 SHA-256 审计链（自动对手机号、身份证、邮箱与密钥 PII 脱敏），支持管理员一键校验篡改或删行。

---

## 界面预览

![WikiVela 维拉工作台：最近更新与全部知识库](./docs/workspace-images/ink-desktop.png)

<details>
<summary>展开查看：企业治理控制台、跨库搜索、原文并排阅读与移动端适配</summary>

#### 企业治理与防篡改审计链
![企业治理与防篡改审计链校验](./docs/workspace-images/ink-enterprise.png)

#### 跨库全局搜索（Ctrl/⌘ + K）与原文并排阅读
![跨库查找与关键词高亮](./docs/workspace-images/ink-search.png)

![回答与原文出处并排阅读](./docs/workspace-images/ink-preview.png)

#### 移动端自适应（390px 零横向溢出）
<p>
  <img src="./docs/workspace-images/ink-mobile.png" width="42%" alt="移动端工作台">
  &nbsp;&nbsp;
  <img src="./docs/workspace-images/answer390.png" width="42%" alt="移动端回答与引用">
</p>

> 以上界面截图均基于隔离的合成测试数据生成，不涉及任何真实企业数据或生产密钥。

</details>

---

## 架构设计

WikiVela 采用**前后端分离 + 轻量单机内核**架构，将检索安全边界、异步处理与企业协议网关清晰解耦：

```mermaid
flowchart TD
    UI["Web 工作台 & 企业治理台\n(React 19 + TypeScript + Vite)"] --> API
    BOT["企业微信 WXBizMsgCrypt / 飞书事件 2.0\n网页嵌入 / 作用域 Open API"] --> API

    subgraph Backend["WikiVela FastAPI 后端服务"]
        API["REST & SSE 网关\n(OIDC PKCE SSO · 动态 RBAC · 持久化限流)"]
        ING["多格式解析与异步队列\n(.md/.txt/.pdf+OCR/.docx/.xlsx/.pptx/.csv/.html)"]
        RET["先授权混合检索引擎\n(Epoch 缓存 · BM25Plus · BLAS 向量余弦 · RRF)"]
        WIKI["团队 Wiki & 自动整理\n(来源追踪 · 变更影响 · 修订对比)"]
        AGT["ReAct 业务助手 & MCP 网关\n(多步轨迹 · 写操作审批 · SSRF 防护)"]
        SYNC["数据源中心 & 持久调度器\n(飞书 / Confluence / GitLab · 429 退避)"]
    end

    API --> ING & RET & WIKI & AGT & SYNC
    ING & RET & WIKI & AGT & SYNC --> DB[("SQLite WAL + 版本化迁移\n(文档/分块/向量/任务/防篡改审计链)")]
    RET -. "可选接入" .-> LLM["对话与向量模型\n(OpenAI / DeepSeek / Qwen / Ollama 等)"]
    ING -. "可选接入" .-> OCR["外部 OCR HTTP 服务\n(WIKIVELA_OCR_ENDPOINT)"]
```

| 模块 | 核心职责 | 关键目录 |
| --- | --- | --- |
| **Web 工作台** | 知识库管理、流式问答与溯源阅读、Wiki、业务助手、数据源与企业治理台 | `frontend/src/` |
| **核心知识与检索** | 权限空间、文档版本状态机、Epoch 一致性缓存与混合检索排序 | `backend/services/`, `backend/retrieval/`, `backend/storage/` |
| **多格式解析与异步入库** | 8 类格式解析、表格保真切分、OCR 钩子与 `202` 异步导入批次 | `backend/ingestion/`, `backend/enterprise/async_ingest.py` |
| **业务助手与 MCP** | 多步推理执行器、工具注册与审批流、MCP HTTP 客户端 | `backend/agents/`, `backend/api/agents.py` |
| **数据源、任务与企业治理** | 增量连接器、持久队列、OIDC SSO、部门动态 RBAC、真企微/飞书协议、审计哈希链与迁移 | `backend/integrations/`, `backend/jobs/`, `backend/enterprise/` |

---

## 快速开始

### 方式一：本地源码启动（推荐开发与单机体验）

前置环境：Python 3.11+、Node.js 22+、[uv](https://docs.astral.sh/uv/)。默认以「本地检索预览」模式运行，**无需预先配置任何模型密钥**。

#### 1. 启动后端（Windows PowerShell）

```powershell
# 克隆仓库
git clone https://github.com/ClayExc/wikivela.git
cd wikivela

# 创建虚拟环境并安装依赖
uv venv --python 3.11 .venv
uv pip install --python .\.venv\Scripts\python.exe -r requirements.txt

# 复制环境模板并启动服务（默认监听 http://127.0.0.1:8100）
Copy-Item .env.example .env
$env:WIKIVELA_DATA_DIR = "./data/team"
.\.venv\Scripts\python.exe run.py
```

<details>
<summary>Linux / macOS 启动命令</summary>

```bash
uv venv --python 3.11 .venv
uv pip install --python .venv/bin/python -r requirements.txt
cp .env.example .env
WIKIVELA_DATA_DIR=./data/team .venv/bin/python run.py
```

</details>

启动后可访问 `http://127.0.0.1:8100/health` 查看健康状态，或访问 `http://127.0.0.1:8100/docs` 查看完整 OpenAPI 文档。

#### 2. 启动前端工作台

另开一个终端窗口：

```powershell
Set-Location frontend
npm ci
npm run dev
```

浏览器打开 `http://127.0.0.1:3100`。首次空库启动时，按页面引导创建首个管理员账号即可进入工作台（也可通过 `.\.venv\Scripts\python.exe -m scripts.bootstrap_admin --username owner` 命令行初始化）。

<details>
<summary>想一键体验内置示例数据？</summary>

停止后端后，使用独立演示目录初始化示例知识库与测试账号（仅限本机体验，切勿导入内部敏感资料）：

```powershell
$env:WIKIVELA_DATA_DIR = "./data/demo"
.\.venv\Scripts\python.exe -m scripts.seed_demo
.\.venv\Scripts\python.exe run.py
```

演示账号清单见 [scripts/seed_demo.py](./scripts/seed_demo.py#L25-L52)。如需重置演示库，执行 `.\.venv\Scripts\python.exe -m scripts.reset_demo_data`。

</details>

### 方式二：Docker Compose 容器化部署

项目在 `deploy/` 目录下提供了多阶段生产 `Dockerfile`、`docker-compose.yml`、Nginx 反向代理与 SQLite 备份恢复脚本（详见 [deploy/README.md](./deploy/README.md)）：

```bash
cp .env.example .env
# 编辑 .env，至少修改 WIKIVELA_SESSION_SECRET 为高强度随机串
docker compose -f deploy/docker-compose.yml up -d --build
```

> 说明：当前发版环境宿主机未启动 Docker 守护进程，容器编排文件已按生产规范就绪但尚未在本次发版机执行 `docker compose up` 实机构建验证；生产上线前建议在目标 Linux 服务器完成容器构建与健康检查。

---

## 模型接入与数据源

### 对话与向量模型

对话模型与向量模型可分别配置，支持在 `.env` 中预配或由系统管理员在「模型设置」页在线试连、启用与恢复：

| 类型 | 支持的服务商与协议 |
| --- | --- |
| **云端对话模型** | OpenAI、DeepSeek、Qwen（通义千问）、智谱 GLM、腾讯混元、Gemini、MiniMax、NVIDIA |
| **本地与网关** | Ollama、LiteLLM、任意 OpenAI 兼容端点 |
| **向量后端** | `ngram_cosine`（默认零下载轻量向量）、`sentence_transformers`（本地 BGE 等）、`openai_compatible` |

示例（对接本地 Ollama）：

```dotenv
WIKIVELA_LLM_PROVIDER=ollama
WIKIVELA_LLM_MODEL=qwen2.5:14b
```

通过命令行验证模型连通性：

```powershell
.\.venv\Scripts\python.exe -m scripts.check_model --list
.\.venv\Scripts\python.exe -m scripts.check_model
```

详细配置、安全提示与旧库向量重建步骤见 [docs/MODELS.md](./docs/MODELS.md)。

### 外部数据源与企业协议

| 接入类别 | 支持范围 | 配置入口与说明 |
| --- | --- | --- |
| **本地多格式导入** | `.md` / `.txt` / `.pdf`（含 OCR 钩子）/ `.docx` / `.xlsx` / `.pptx` / `.csv` / `.html` | 知识库上传或「企业治理 → 异步多格式导入」 |
| **外部知识同步** | 飞书知识库、飞书云盘、Confluence Cloud、GitLab | 「数据源与渠道」可视化配置或 CLI（[docs/SOURCES.md](./docs/SOURCES.md)） |
| **企业单点登录** | 标准 OIDC / OAuth2（授权码 + PKCE S256） | 「企业治理 → SSO 与组织权限」，密钥通过 `WIKIVELA_SSO_<ALIAS>_SECRET` 注入 |
| **企业机器人协议** | 企业微信 `WXBizMsgCrypt`、飞书事件订阅 2.0 | `/api/v1/enterprise/protocols/{wecom,feishu}/{channel_id}`，支持后台一键本机加密往返自检 |

---

## 实测性能与容量边界

以下数据均通过独立压测脚本 [scripts/benchmark_scale.py](./scripts/benchmark_scale.py) 在隔离目录实测产生（真实生成 `.md` / `.xlsx` / `.csv` 混合文档，叠加 20 线程并发混合检索 + 40 次后台并发 SQLite 写入；完整报告见 [docs/v07/SCALE_BENCHMARK.md](./docs/v07/SCALE_BENCHMARK.md)）：

| 实测指标 | 部门级规模（100 文档 / 2,150 分块） | 万级分块规模（500 文档 / 10,750 分块） |
| --- | --- | --- |
| 批量解析与入库耗时 | 11.19 s（192.1 chunks/s） | 51.65 s（208.1 chunks/s） |
| SQLite 数据文件体积 | 9.72 MB | 47.38 MB |
| 并发检索负载 | 20 并发 × 100 次查询 + 40 后台写 | 20 并发 × 100 次查询 + 40 后台写 |
| **稳态混合检索吞吐（QPS）** | **93.83 req/s** | **17.68 req/s** |
| **稳态 P50 / P95 / P99 延迟** | **206 ms / 280 ms / 296 ms** | **1,097 ms / 1,296 ms / 1,368 ms** |
| 冷启动首次查询（写入失效重建） | 3.78 s | 13.49 s |
| SQLite 锁冲突（查询 / 后台写入） | **0 / 0** | **0 / 0** |
| 进程峰值内存（Peak RSS） | 205 MB | 389 MB |

**诚实的适用边界与升级触发线**：

- **当前最佳适用区**：单机部署的中小企业与部门级知识库（**≤ 500–2,000 份文档 / ≤ 1–5 万活跃分块**），稳态并发下可保持零锁冲突与百毫秒至秒级响应。
- **何时需要升级外置数据库**：当活跃分块突破 **5–10 万 chunks**、存在**高频持续写入与实时高并发检索叠加**（每次写入后触发缓存冷重建），或需要**多副本水平扩容 / 高可用主从切换**时，需将存储与检索迁移至 `PostgreSQL + pgvector + Redis` 与对象存储（S3/MinIO）。

---

## 开发、测试与离线评测

安装开发依赖后可运行全量自动化回归、离线检索评测与规模压测：

```powershell
# 后端全量测试（85 项自动化用例）
uv pip install --python .\.venv\Scripts\python.exe -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest -q

# 检索离线评测与规模化并发压测
.\.venv\Scripts\python.exe -m scripts.evaluate_retrieval
.\.venv\Scripts\python.exe -m scripts.evaluate_v03
.\.venv\Scripts\python.exe scripts\benchmark_scale.py

# 前端类型检查、组件单测（27 项）与生产构建
Set-Location frontend
npm run typecheck
npm test
npm run build
```

---

## 版本演进与路线图

| 版本 | 核心里程碑 | 详细文档 |
| --- | --- | --- |
| **v0.1 – v0.2** | 权限隔离工作台、混合检索、原文溯源、墨蓝阅读体验统一、外部数据源 CLI | [docs/SOURCES.md](./docs/SOURCES.md) |
| **v0.3** | 模型设置与在线试连、资料分块预览、检索检查面板、向量重建与兼容降级 | [docs/V03_ACCEPTANCE.md](./docs/V03_ACCEPTANCE.md) |
| **v0.4** | 团队 Wiki、来源变更影响追踪、修订历史对比恢复、按内容自动整理专题 | [docs/V04_ACCEPTANCE.md](./docs/V04_ACCEPTANCE.md) |
| **v0.5 – v0.6** | ReAct 业务助手、审批制写工具、MCP 接入、可视化数据源中心、持久队列、开放 API 与企业渠道 | [docs/V05_V06_HANDOFF.md](./docs/V05_V06_HANDOFF.md) |
| **v0.7（当前）** | `.xlsx/.pptx/.csv/.html` + OCR 异步入库、真企微/飞书协议、OIDC PKCE SSO、部门动态 RBAC、持久化限流、防篡改审计链、版本化迁移与 Epoch 检索加速 | [docs/V07_ENTERPRISE_HANDOFF.md](./docs/V07_ENTERPRISE_HANDOFF.md) |
| **v0.8（规划）** | PostgreSQL + `pgvector` 分布式存储适配、SQLite FTS5 持久化倒排索引、Docker CI 实机验证、多模态图文理解 | — |
