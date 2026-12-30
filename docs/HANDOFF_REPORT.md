# WikiVela（维拉）v0.1.0 交付核验与 Codex 交接报告

- **项目名称**：英文名 `WikiVela`（仓库名 `wikivela`），中文名 `维拉`（企业级智能知识库与业务助手平台）
- **独立开发路径**：`E:\workspace\WikiVela`（原项目 `E:\workspace\personal-kb-qa-system` 全程只读未修改）
- **开发事实记录**：本首版由 Gemini 4 Neon（AI 辅助开发）按 `AI_HANDOFF.md`、《WikiVela 产品守则》与《调研及精简清单》独立设计并实现。WeKnora 仅提供公开产品思路启发，未拉取、复制或改写其任何源码、镜像、界面、文案、图标或品牌资产。
- **交付版本状态**：首版可运行、可操作、可验证（`0.1.0`）；**大模型生成质量**与**神经向量召回质量**诚实标为 **未验证**；存在 1 项需要人工决断的 **CONFLICT**（见第二节）。

---

## 一、快速入口与运行验证命令

| 用途 | 命令 / 入口 |
|---|---|
| 后端启动（独立端口 `8100`） | `Set-Location E:\workspace\WikiVela; .\.venv\Scripts\python.exe run.py` |
| 前端启动（独立端口 `3100`） | `Set-Location E:\workspace\WikiVela\frontend; npm run dev` |
| 初始化演示数据 | `.\.venv\Scripts\python.exe scripts\seed_demo.py`（加 `--with-failed-v2` 可直接进入 U1 故障演示态） |
| 安全重置演示数据 | `.\.venv\Scripts\python.exe scripts\reset_demo_data.py`（仅作用于带 `demo_marker.json` 的本仓库 `data/`） |
| 后端自动化测试与覆盖率 | `.\.venv\Scripts\python.exe -m pytest --cov=backend --cov-report=term-missing` |
| 前端类型检查、单测与构建 | `Set-Location frontend; npm run typecheck; npm test; npm run build` |
| 访问地址 | 工作台 `http://127.0.0.1:3100` · OpenAPI `http://127.0.0.1:8100/docs` · 健康检查 `http://127.0.0.1:8100/health` |

演示登录账号（真实 PBKDF2-SHA256 哈希与服务端 Bearer 会话令牌）：
- 普通员工：`employee` / `Employee@WikiVela2026`（仅 `kb-public`）
- 财务专员：`finance` / `Finance@WikiVela2026`（`kb-public` + `kb-finance`）
- 系统管理员：`admin` / `Admin@WikiVela2026`（全空间治理权）

---

## 二、CONFLICT 与未验证项声明（诚实边界）

### 1. CONFLICT：GitHub 远程仓库改名请求与只读/禁推送约束冲突

- **冲突来源**：
  - 用户对话要求：“并同步帮我把 github 跟项目名称改掉 不要这么 low 了 就叫 wikivela”。
  - `AI_HANDOFF.md` 与《产品守则》硬性约束：“原项目 `E:\workspace\personal-kb-qa-system` 只读保留……不得读取旧密钥、迁移私人数据、上传源码、代为提交发布”；“任何时候都不替开发者自动执行不可逆动作（不自动 `git commit`、`push` 或发布）”。
- **当前处理**：
  - 已将全新独立项目完整命名为 **WikiVela**（包名 `wikivela-web`、应用名 `WikiVela`、所有页面标题/Logo/文档/环境变量前缀 `WIKIVELA_*` 统一为 WikiVela）。
  - **未修改** `E:\workspace\personal-kb-qa-system`，**未自动执行** `git commit`、`git push` 或远程 `ClayExc/personal-kb-qa-system` 改名操作。
- **建议用户/Codex 确认后自行执行的命令**（二选一）：
  - 方案 A（推荐，保留旧仓库历史，为 WikiVela 建独立新仓库）：
    ```powershell
    Set-Location E:\workspace\WikiVela
    git init
    git add .
    git commit -m "feat: initial WikiVela v0.1.0"
    gh repo create wikivela --private --source=. --remote=origin --push
    ```
  - 方案 B（若确实要把原仓库直接重命名为 `wikivela`）：
    ```powershell
    gh repo rename wikivela --repo ClayExc/personal-kb-qa-system --yes
    ```

### 2. 未验证项（UNVERIFIED）

| 项目 | 当前状态 | 原因与下一步 |
|---|---|---|
| 外部大模型（LLM）自由生成与长文总结质量 | **未验证** | 按约束未读取旧项目 `.env` 密钥；无 `WIKIVELA_LLM_API_KEY` 时系统诚实以 `retrieval_preview` 模式运行，UI 页头明确标为「检索预览模式（模型生成未验证）」。 |
| 神经向量模型（如 `BAAI/bge-m3`）离线召回指标 | **未验证** | 默认使用零下载的 `ngram_cosine` 词法向量 + BM25 RRF（`is_neural_embedding=false`）；后续配置 `WIKIVELA_EMBEDDING_BACKEND=sentence_transformers` 后在独立黄金集上正式评测。 |
| 正式检索质量指标（HitRate / MRR / nDCG） | **未验证** | 本轮 12 题仅作首轮业务演示与边界回归，正式评测按 `AI_HANDOFF.md` 留到独立评测阶段。 |

---

## 三、首轮业务验收实测结果（12 题 + 扩展边界）

### 1. 实测执行汇总

| 验证套件 | 命令 | 实际执行数 | 结果 | 耗时 / 覆盖率 |
|---|---|---|---|---|
| 后端 Pytest 全量套件 | `.\.venv\Scripts\python.exe -m pytest --cov=backend --cov-report=term-missing` | **17 项**（含 12 题规格全部覆盖 + 采购零硬编码 + 安全/SSE/冲突/瞬时重试/规则复核/重置护栏） | **17 passed, 0 failed** | 29.88s · 语句覆盖率 **86%**（`2626` 语句） |
| 前端 TypeScript 检查 | `npm run typecheck` | 全量 `src/` | **0 errors** | < 3s |
| 前端 Vitest 组件与零轮询单测 | `npm test` | **5 项**（含 65 秒空闲零轮询验证、403 原文抽屉、真实登录） | **5 passed, 0 failed** | 3.63s（零警告） |
| 前端 Vite 生产构建 | `npm run build` | `dist/` 产物 | **成功** | 3.35s（JS `298.09 kB` / gzip `88.42 kB`） |
| 真实浏览器全链路 E2E | 内置浏览器访问 `http://127.0.0.1:3100/`（后端 `8100` 实时运行） | **6 步主路径**（登录 → 查一条 → 点原文 → 换日期 → 财务查附件 → 管理员撤权 → 重开旧会话隐藏 + 追问） | **6/6 PASS，零 Console Error** | 证据截图见浏览器验证记录 |
| 演示数据复位验证 | `.\.venv\Scripts\python.exe scripts\reset_demo_data.py` | 清理并重建 3 账号、2 空间、3 样本 | **成功** | < 2s |

### 2. 12 题验收矩阵（绑定真实证据）

| 场景 ID | 验收判据摘要 | 自动化证据 | 真实实例/浏览器证据 | 状态 |
|---|---|---|---|---|
| **V1-1 / V1-2** | 6000 元在 `2026-06-30` 与 `2026-07-01` 结论相反，各引 `v1.0` / `v2.0` 原文 | `tests/test_acceptance_12_scenarios.py::test_v1_cross_version_date_switch` | 浏览器 Step 2 & Step 3 实测通过并打开第 34-40 行原文抽屉 | **通过（检索预览模式）** |
| **V2-1 / V2-2** | 新版 `7999 元` 不触发、`8000 元` 触发总监审批，展示原文与生效日 | `tests/test_acceptance_12_scenarios.py::test_v2_amount_boundary_7999_vs_8000` | HTTP + SSE 全链路验证通过 | **通过（检索预览模式）** |
| **P1-1 / P1-2** | 财务可见 `FIN-AUDIT-MARK-902` 附件与 9 项清单；员工回答/引用/清单/预览/403 强选空间均零泄露 | `tests/test_acceptance_12_scenarios.py::test_p1_role_isolation_finance_vs_employee` | 浏览器 Step 2（员工仅见公共库）与 Step 4（财务见附件与 9 项清单）通过 | **通过** |
| **P2-1 / P2-2** | 管理员撤销 `finance` 对 `kb-finance` 权限后，重问无缓存、旧会话整条隐藏、原引用直达 `403`、追问返回 `insufficient_evidence` 零泄露 | `tests/test_acceptance_12_scenarios.py::test_p2_revocation_blocks_reask_history_direct_citation_and_followup` | 浏览器 Step 5 & Step 6 实测通过；浏览器发现“无日期追问落入追问日期而非证据不足”后已修复并新增回归断言 | **通过** |
| **Q1-1 / Q1-2** | 缺申请日且跨版本结论相反时追问申请日（追问补日期/再换日期均正常）；无依据加班夜宵与打车补贴拒答不编造 | `tests/test_acceptance_12_scenarios.py::test_q1_missing_date_clarification_and_insufficient_evidence` | 自动化全链路通过 | **通过（检索预览模式）** |
| **U1-1 / U1-2** | 新版解析失败不标生效、不退回已失效 `v1.0`；修复重试（含瞬时失败原样重试与替换文件重试）后转为 `ready`；重复导入返回 `409` 仅一份索引无重复引用 | `tests/test_acceptance_12_scenarios.py::test_u1_failed_version_protection_retry_and_duplicate_import` + `test_transient_parse_failure_recovers_via_plain_retry` | 自动化全链路通过 | **通过** |

### 3. 过程中真实暴露并已修复的缺陷样本（无隐藏）

1. **PyYAML 非法日期提前抛 `ValueError`**：`samples/public_reimbursement_v2_broken.md` 含 `effective_from: 2026-13-45` 时，`yaml.safe_load` 内部日期构造器抛出 `ValueError`，导致预读文号/版本号退回默认值。已改为 `yaml.load(..., Loader=yaml.BaseLoader)` 统一由 `parse_iso_date` 给出字段级错误，保留正确 `policy_code`/`version_label` 归属。
2. **规则文案清洗重复字（“需要要总监审批”）**：`_clean_outcome` 先把 `须由` 替换为 `需要`，紧接着二次判断 `startswith("需")` 导致叠加一个 `要`。已在 `backend/ingestion/rule_extractor.py` 修复。
3. **浏览器实测发现的 P2-2 无申请日追问顺序缺陷**：浏览器中重开会话后 `apply_date` 为空，追问「刚才提到的抽检标记和财务专属复核材料具体是什么？」先触发了公共制度的多版本日期追问而非直接判定 `insufficient_evidence`。已将 `_check_evidence_grounding` 提前至非数值多版本追问之前，并补入 `test_p2_revocation_blocks_reask_history_direct_citation_and_followup` 回归测试。
4. **浏览器实测发现的 4 项界面细节**：流式结束后发送按钮因等待会话列表刷新短暂滞留为“停止”、核心条款摘录带出原始 Markdown 表格竖线、材料清单项与空间 ID 展示原始反引号、治理表「已就绪」徽章窄列折行——均已修复并重新通过 `tsc` + `vitest` + `vite build`。

---

## 四、旧项目 vs WikiVela 对照与取舍记录

### 1. 同一样本只读离线实测对照（旧项目未改一字、未读 `.env`）

对同一批 3 份合成 Markdown（`public_reimbursement_v1.md`、`public_reimbursement_v2.md`、`finance_audit_attachment.md`）运行旧项目 `TextLoader + StructureAwareSplitter + HybridRetriever.bm25_retrieve_scored` 与 WikiVela `QAService` 的实测对照：

| 场景 | 旧项目（`personal-kb-qa-system` BM25 离线基线） | WikiVela v0.1.0 | 判定 |
|---|---|---|---|
| **V1（6000 元报销）** | Top-3 混入 `v2.0` 与 `v1.0`（`mixes_v1_and_v2=true`），无行号定位（`has_line_location=false`），无法按申请日切换，BM25 0.38ms | `2026-06-30` 仅命中 `v1.0 4.2`（需总监审批）；`2026-07-01` 仅命中 `v2.0 4.2`（无需总监审批），均带精确行号，300-410ms（含落库与规则核验） | **新增核心能力** |
| **P1-2（普通员工问大额报销材料与抽检）** | Top-1 与 Top-2 均为 `finance_audit_attachment.md`，**直接泄露 `FIN-AUDIT-MARK-902`**（`leaked_finance_canary=true`），0.32ms | 普通员工仅命中 `WV-FIN-REIMB v2.0 5.1`，`leaked_canary=false`，强行指定 `kb-finance` 返回 `403`，299ms | **新增安全能力（消除高代价越权风险）** |
| **Q1-2（无依据加班夜宵与打车补贴）** | 仍召回 3 段无关文档（含财务密件 `FIN-AUDIT-MARK-902`），0.43ms | 直接返回 `insufficient_evidence`，`citations=[]`，列出缺失主题，不编造金额，399ms | **新增边界诚实能力** |

### 2. 旧项目行为迁移台账（保留 / 替代 / 暂缓 / 移除 / 回归）

| 旧项目模块/行为 | 新版状态 | 说明 |
|---|---|---|
| SQLite WAL 短连接事务模型 | **保留并重构** | 拆分单体 1223 行 `MetadataStore` 为 `db.py` + 5 个领域仓储，零业务报表混入问答路径 |
| 文档稳定 ID、重复导入检查、失败回滚 | **保留并增强** | 去重改为按 `(kb_id, content_sha256)` 空间隔离，防跨空间探测；分块/向量/规则单事务原子切换 |
| BM25 + 向量召回 + 加权 RRF + 去重与多样性 | **保留并精简** | `HybridRetriever` 从 980 行精简至 ~220 行，移除结果缓存、Redis 与阻塞型 Reranker；先授权与版本过滤再召回 |
| `CitationValidation` 与 `CitationStreamFilter` | **保留（显式复用）** | 复用并精简自 `personal-kb-qa-system/backend/chains/citations.py`，保障跨分片流式过滤越界 `[N]` |
| Markdown 表格完整行保真切分 | **替代** | 独立重写为 `markdown_parser.py`，新增 Frontmatter 校验、标题路径、条款号与 1-based 行号 |
| 流式 SSE 完成后落库、取消不存残缺消息 | **保留并统一** | 合并旧项目重复的 sync/stream 准备和收尾逻辑为单一 `QAService._prepare_plan` + `stream_chat` |
| 前端页头 5 组 10s/30s 运维轮询 | **移除（减法验收通过）** | `app.test.tsx` 验证空闲聊天页 65 秒内零额外后台请求；仅处理中文档短时刷新并在完成后停止 |
| Redis 协调、分布式锁、检索缓存 | **移除** | 单实例首版用 SQLite 事务与唯一索引保证幂等，零缓存消除撤权后陈旧泄露风险 |
| A2A Subagent 适配层、HyDE、CPU Reranker | **移除 / 暂缓** | 首版无外部 A2A 调用方，材料清单直连已授权证据；重排待独立黄金集评测证明收益后再按需引入 |
| PDF / Office / OCR 解析、离线黄金集评测、备份恢复 CLI | **暂缓** | 首版明确仅支持 `.md` 并通过 `/api/v1/formats` 与上传校验诚实声明其余格式为 `planned` |
| 保留项回归数量 | **0 回归** | 所有保留能力均经自动化测试与浏览器实测验证通过 |

---

## 五、变更清单、复用来源与第三方许可

### 1. WikiVela 独立新建文件清单（核心源码）

- **后端（`E:\workspace\WikiVela\backend\`）**：`main.py`、`core/{config,deps,exceptions,security}.py`、`storage/{db,auth_repo,space_repo,document_repo,session_repo,audit_repo}.py`、`ingestion/{markdown_parser,rule_extractor,embeddings}.py`、`retrieval/{version_resolver,hybrid_retriever}.py`、`qa/{citations,query_understanding,rule_evaluator,llm_client}.py`、`services/{auth_service,space_service,document_service,qa_service}.py`、`schemas/{auth,space,document,qa}.py`、`api/{auth,spaces,documents,chat}.py`。
- **前端（`E:\workspace\WikiVela\frontend\`）**：`src/{App,main,types,index.css,lib/api.ts}`、`src/components/{BrandMark,LoginPage,TopNav,AnswerRenderer,ProvenanceDrawer,ChatWorkspace,GovernancePanel}.tsx`、`src/test/{setup,app.test}.tsx`。
- **样本、脚本与文档**：`samples/{public_reimbursement_v1.md,public_reimbursement_v2.md,finance_audit_attachment.md,public_reimbursement_v2_broken.md,acceptance_12_cases.json}`、`scripts/{seed_demo,reset_demo_data}.py`、`tests/{test_acceptance_12_scenarios,test_generic_rules_no_hardcoding,test_security_and_lifecycle}.py`、`docs/{ACCEPTANCE_SCENARIOS,ARCHITECTURE,HANDOFF_REPORT}.md`、`README.md`、`run.py`。

### 2. 复用自本人旧项目（`personal-kb-qa-system`）的模块

| WikiVela 模块 | 来源模块 | 复用方式 |
|---|---|---|
| `backend/qa/citations.py` | `personal-kb-qa-system/backend/chains/citations.py` | 直接精简复用（保留 `validate_citations` 与 `CitationStreamFilter` 核心算法） |
| `backend/storage/db.py` | `personal-kb-qa-system/backend/storage/metadata_store.py` | 沿用 SQLite WAL 短连接事务模式，全部表结构与 5 个领域仓储独立重写 |
| `backend/retrieval/hybrid_retriever.py` | `personal-kb-qa-system/backend/retriever/hybrid_retriever.py` | 沿用 jieba BM25 + 向量 + 加权 RRF + n-gram 去重与多样性思路，移除缓存/Redis/Reranker 独立重写 |
| `backend/ingestion/markdown_parser.py` | `personal-kb-qa-system/backend/document_processor/splitters/structure_splitter.py` | 沿用 Markdown 表格按完整行切分思路，新增 Frontmatter、条款层级与精确行号 |

### 3. 第三方开源依赖与许可（取自本机已安装元数据）

- **Python 运行与测试依赖**：`fastapi 0.115.4`（MIT）、`uvicorn 0.34.0`（BSD-3-Clause）、`python-multipart 0.0.20`（Apache-2.0）、`pydantic 2.10.3`（MIT）、`pydantic-settings 2.10.1`（MIT）、`PyYAML 6.0.3`（MIT）、`jieba 0.42.1`（MIT）、`rank-bm25 0.2.2`（Apache-2.0）、`numpy 2.1.3`（BSD-3-Clause）、`httpx 0.28.1`（BSD-3-Clause）、`pytest 8.3.3`（MIT）、`pytest-cov 6.0.0`（MIT）。
- **前端依赖**：`react 19.3.1`（MIT）、`react-dom 19.3.1`（MIT）、`lucide-react 0.469.0`（ISC）、`vite 6.4.6`（MIT）、`tailwindcss 4.3.5`（MIT）、`@tailwindcss/vite 4.3.5`（MIT）、`@vitejs/plugin-react 4.7.0`（MIT）、`typescript 5.9.3`（Apache-2.0）、`vitest 3.2.7`（MIT）、`@testing-library/react 16.3.3`（MIT）、`@testing-library/user-event 14.6.15`（MIT）、`@testing-library/jest-dom 6.9.1`（MIT）、`jsdom 26.1.0`（MIT）。

---

## 六、给 Codex 接手后的优先复核建议

1. **先原样重跑交付结果**：依次执行 `pytest --cov=backend`、`frontend` 下 `npm run typecheck && npm test && npm run build`，启动 `8100`/`3100` 按「查一条 → 点原文 → 换日期 → 撤权限 → 再追问」人工走查一遍。
2. **重点审查业务边界与数据安全**：
   - 检查 `backend/qa/rule_evaluator.py` 与 `backend/ingestion/rule_extractor.py` 对复杂多档阶梯阈值（例如三档审批：`<5000` / `5000-20000` / `>=20000`）或含免责例外条款的泛化能力。
   - 检查 `backend/services/qa_service.py` 中 `insufficient_evidence` 对中英文混合专有术语的召回/拒答边界，避免误拒或误答。
   - 检查并发上传与重试时的 SQLite 锁竞争表现。
3. **接入真实 LLM 与神经向量后的专项验证**：配置真实 API Key / 本地向量模型后，重点验证 `llm_client.py` 流式引用过滤、真实模型不反转确定性规则结论、以及黄金集离线检索指标。

---

## 七、对 Codex《WikiVela｜WeKnora 源码研究与设计判断》的只读备忘（未改代码）

已完整通读 `E:\workspace\personal-kb-qa-system\docs\WikiVela-Codex独立研究.md`（按要求只读、未改动当前首版代码），结合首版实际实现记录 4 条最值得 Codex 复审时直接验证的点：

1. **赞同「先换普通产品手册试用」（开篇与第 五 节）**：当前 `markdown_parser.py` 对无 YAML Frontmatter 的普通 Markdown 已可自动回退文件名与标题，但管理台表单、日期筛选与示例卡片仍偏向制度场景语境；用一份完全无关的产品手册走一遍“建库 → 授权同事 → 提问 → 更新”，能第一时间测出通用知识库体验断点。
2. **赞同「字符 n-gram 近重复去重风险」（第 3.3 节与文末实验）**：当前 `backend/retrieval/hybrid_retriever.py` 仍保留 `context_dedup_threshold = 0.82` 的字符 3-gram Jaccard 去重。若同一文档/同日有效条款中存在两行仅差数字、日期或否定词的独立表格行，该阈值确实存在误合并风险；后续优化应优先改为按 `(version_id, chunk_id / section_path)` 身份去重并保护数值/否定词。
3. **赞同「任务尝试序号与迟到任务覆盖保护」（第 5 节）**：当前首版单实例同步入库暂无并发乱序写入，但在未来改为异步任务队列或支持并发替换重试时，需在 `complete_version_atomic` 中增加 `WHERE attempt_count = ?` 条件更新，防止慢任务回写覆盖新尝试。
4. **赞同「引用锚点修订比对」（第 4 节）**：当前 `message_citations` 校验 `kb_id` 授权与 `version.index_status == 'ready'`，已在版本级隔离新旧修订；未来若支持同版本原地修订或片段级编辑，需补充 `chunk_revision / content_sha256` 锚点核对。

