<p align="center">
  <img src="./docs/workspace-images/wikivela-brand-v07.png" width="100%" alt="WikiVela 维拉 · 企业知识库与智能助手">
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Version-v1.0.0--rc1-233d70" alt="Version v1.0.0-rc1">
  <img src="https://img.shields.io/badge/Python-3.11+-3776ab" alt="Python 3.11+">
  <img src="https://img.shields.io/badge/Frontend-React%2019%20%2B%20TypeScript-1f6feb" alt="React 19 + TypeScript">
  <img src="https://img.shields.io/badge/Storage-SQLite%20WAL%20%7C%20PG%2Bpgvector-354865" alt="SQLite WAL | PG+pgvector">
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

**WikiVela（维拉）** 是一款支持私有化部署的企业知识库与智能助手平台。团队可以把本地文档、飞书、Confluence 和 GitLab 中的资料汇集到知识库，用同一批资料回答问题、维护 Wiki 和执行任务。

![从资料检索到团队协作，维拉的三种使用方式](./docs/workspace-images/wiki-capabilities-v07.png)

成员可以直接查找资料，也可以指定文档继续追问。没有配置对话模型时，维拉会展示匹配的原文摘录。管理者可以复核来源、发布主题页，并在资料更新后查看受影响的内容。

---

## 核心特性

### 1. 多格式工业解析与异步批量入库
- **8 类企业文档格式**：原生支持 Markdown (`.md`)、纯文本 (`.txt`)、文字型 PDF (`.pdf`)、Word (`.docx`)、Excel (`.xlsx`，多工作表表头保真 Markdown 表格与行范围定位)、PowerPoint (`.pptx`，逐页正文、嵌入表格与演讲者备注)、CSV (`.csv`，UTF-8/BOM/GB18030 自动探测) 与 HTML (`.html/.htm`，剔除脚本样式语义抽取)。
- **扫描件 PDF 外部 OCR 钩子**：配置 `WIKIVELA_OCR_ENDPOINT` 后自动转交外部 OCR 服务识别并保留页码定位；未配置时保持安全拒收，绝不写入空白索引。
- **非阻塞异步入库队列**：企业批量上传接口（`202 Accepted`）支持大文件队列化解析与逐文件状态追踪，单文件失败互不拖垮，并支持单条失败项原地重试。

### 2. 先授权过滤的增量混合检索、同业分组召回与精排
- **按版本增量索引 + 延迟合并向量视图**：采用 BM25 + BLAS 向量余弦 + 加权 RRF 融合 + 可选 `Qwen3-Reranker` 精排（内置超时自动回退 RRF 与恢复后固定查询探针）。在万级分块规模下写后首查 P95 压降至 **48.77 ms**、20 并发吞吐达 **65.26 QPS**。
- **同业对比分组召回与财务表格精析**：多轮追问自动补全公司与报告期，在授权范围内按公司分组配额召回防止结果集中于单一企业；表格分块保留多级表头、单位、脚注并区分单季与累计/归母口径。
- **结构化 FAQ 与复合多意图拆解**：支持单意图严格 6 条件直出与复合多意图子问题拆解；支持按接收方权限交集（`操作者 ∩ 接收方`）与查询时点（`as_of_time`）过滤，输出逐项核对结论与出处并标明缺依据内容；新财报发布但暂无最新点评时自动分列「最新披露数据」与「此前研究判断」。

### 3. 知识组织、研报变更追踪与自维护 Wiki / 轻量图谱
- **文件夹树、分块微调与段落级双索引原子切换**：支持多级文件夹管理与分块在线修正（409 乐观锁/回滚）；文档更新按变更段落局部更新全文索引与向量索引，校验两套索引同版对齐后原子切换并清除旧缓存，杜绝同一答复混用新旧数据。
- **研报变更追踪与精准复核清单**：提取新旧研报预测值、评级与原文依据，程序按 `(公司, 研究团队, 预测期)` 逐项比对（跨团队不误判改口）；盈利预测下调而评级不变时，沿段落级引用血缘只列出沿用旧预测的简报、Wiki 与客户答复，精准跳过仅引用评级或历史数据的材料。
- **自维护 Wiki、路演简报批注保护与轻量图谱**：财报更正期间自动暂停关联 FAQ 直答，路演简报/Wiki 仅定向更新受影响段落并完整保留研究员批注；内置可溯源轻量实体关系图谱与可选 1–2 跳授权多跳检索。

### 4. ReAct 业务助手、防漂移审批与双向 MCP 生态
- **结构化规划、并行只读与断点恢复**：助手支持多步任务规划、只读工具并行执行、临时故障有上限重试、中断恢复与只读回放；支持用户/空间严格隔离的跨会话长期记忆（含来源核验与一键遗忘）。
- **防漂移审批流**：写操作审批生成目标文档版本、参数与助手配置快照指纹，执行前二次校验防配置或版本漂移，并记录幂等回执。
- **双向 MCP（Client + Standard Server）**：既可安全调用外部 HTTP MCP 工具（内置 SSRF 与内网拦截），也可作为标准 JSON-RPC 2.0 Streamable HTTP MCP Server（`/api/v1/mcp/server`）向外部客户端暴露只读知识检索、原文读取、Wiki 与 FAQ 工具，受作用域 Token 与用户实时权限交集严格管控。

### 5. 多源同步、网页导入、企业渠道与双存储部署
- **五类外部数据源与授权网页导入**：统一管理飞书知识库、飞书云盘、Confluence Cloud、GitLab 与授权网页导入（URL 去重版本化、SSRF 逐跳拦截），配合持久任务队列、周期调度与 429/5xx 退避。
- **企业身份治理、渠道协议与可观测性**：内置 OIDC/PKCE S256 SSO、部门动态 RBAC（转岗保留独立授权、离职即时吊销）、持久化限流、防篡改 SHA-256 审计链、企微 `WXBizMsgCrypt` / 飞书事件 2.0 网关、`/metrics` Prometheus 指标、`/health/{live,ready}` 探针及 Grafana 看板模板。
- **双存储与容灾恢复**：默认零依赖 SQLite WAL + 本地相对指针对象存储，提供可选 PostgreSQL 16 + `pgvector` 适配层、AWS SigV4 S3/MinIO 对象存储与 SHA-256 校验跨目录热备/冷恢复脚本。

---

## 界面预览

![WikiVela 维拉工作台：最近更新与全部知识库](./docs/workspace-images/wordmark-home.png)

<details>
<summary>查看登录页、紧凑布局、企业治理、搜索和移动端界面</summary>

#### 登录与紧凑布局
![维拉账号登录](./docs/workspace-images/wordmark-login.png)
![收起侧栏后的知识库工作台](./docs/workspace-images/wordmark-collapsed.png)

#### 企业治理与防篡改审计链
![企业治理与防篡改审计链校验](./docs/workspace-images/wordmark-enterprise.png)

#### 跨库全局搜索（Ctrl/⌘ + K）与原文并排阅读
![跨库查找与关键词高亮](./docs/workspace-images/wordmark-search.png)

![搜索命中段落与原文并排阅读](./docs/workspace-images/wordmark-preview.png)

#### 移动端自适应（390px 零横向溢出）
<p>
  <img src="./docs/workspace-images/wordmark-mobile.png" width="42%" alt="移动端工作台">
  &nbsp;&nbsp;
  <img src="./docs/workspace-images/answer390.png" width="42%" alt="移动端回答与引用">
</p>

> 界面截图使用独立演示库。移动端回答使用本地测试服务生成的示例内容。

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

项目在 `deploy/` 目录下提供 Dockerfile、Compose 配置、Nginx 反向代理与 SQLite 备份恢复脚本。详见[部署与恢复指南](./deploy/DEPLOYMENT.md)。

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

## 实测性能与离线评测

以下数据均在隔离数据目录中通过独立可复现脚本实测产生（万级分块规模为 500 文档 / 10,750 分块，默认 `ngram_cosine` 向量后端；完整报告见 [docs/benchmarks/retrieval_benchmark.md](./docs/benchmarks/retrieval_benchmark.md)、[docs/benchmarks/retrieval_evaluation.md](./docs/benchmarks/retrieval_evaluation.md)、[docs/benchmarks/graph_ablation.md](./docs/benchmarks/graph_ablation.md) 与 [docs/benchmarks/research_events_eval.md](./docs/benchmarks/research_events_eval.md)）：

| 实测场景（500 文档 / 10,750 分块） | 优化前基线 | 当前实测（3 组独占中位数） |
| --- | --- | --- |
| 30 轮增/改/删写后首次查询（P50 / P95） | `49.56 ms` / `56.32 ms` | **`37.76 ms` / `48.77 ms`**（30/30 旧版彻底消失） |
| 20 线程并发混合检索吞吐（QPS） | `9.86 QPS`（P95 `2945.5 ms`） | **`65.26 QPS`**（P95 `502.9 ms`，+562%） |
| 稳态单次混合检索延迟 | `67.39 ms` | **`12.20 ms`** |
| HTTP `/api/v1/chat` 检索预览 P95 | — | **`87.76 ms`** |
| 进程峰值内存（Peak RSS） | `434.75 MB` | `582.95 MB`（最大值） |

- **60 题冻结评测集四路消融**（`samples/eval_v081_frozen.json`，跨 7 类企业场景，零越权泄漏）：纯混合检索 `raw_rrf` 48/60（Hit@1 `0.8974`）→ 开启 FAQ `58/60`（Hit@1 `0.9487`，误拒 0，误直出 0）→ 组合链路（离线模拟 Reranker/改写）`59/60`（Hit@1 `0.9744` / Recall@5 `1.0` / MRR@5 `0.9872`）。
- **轻量图谱 1–2 跳检索消融**：跨文档多跳 10 题 Hit@1 由 `0.90` 提升至 `1.00`（MRR@5 `0.95 → 1.00`），图谱检索均值耗时 `2.51 ms`，单文档检索零退化，越权泄漏 `0`。
- **研究事件时点分阶段回放与修订提醒审计**：按研究事件严格隔离调优集（3/3）与测试集（8/8），时点穿越 `0`、越权泄漏 `0`、证据遗漏 `0`、排序偏差 `0`；验证 `Qwen3-Reranker` 模拟超时回退与恢复期固定查询回放核对通过；研报修订提醒逐份精确率 `1.0` / 召回率 `1.0`（误报 `0` / 漏报 `0`）。

> 边界说明：以上并发数据基于合成文档与本机轻量 `ngram_cosine` 向量；Reranker/改写/研究事件评测使用本地确定性模拟协议校验链路与降级护栏，真实商用模型（如 `DeepSeek-V4-Flash` / `Qwen3-Reranker`）效果需在接入对应 API 后复测；PostgreSQL+pgvector+MinIO 容器栈已完成适配与配置验证，待目标环境启动 Docker 守护进程后执行实机联调。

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
