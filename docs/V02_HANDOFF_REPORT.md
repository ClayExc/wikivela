# WikiVela（维拉）v0.2 交付与验收交接报告

- **交付阶段**：v0.2（从专项演示到日常知识库）
- **开发目录**：`E:\workspace\WikiVela`
- **基线版本**：`8bbf325` + Codex 并行未提交的检索/问答/登录页/文档改动（完整保留，未执行 `git reset`、`git commit` 或 `git push`）
- **原项目及用户现场数据保护**：`E:\workspace\personal-kb-qa-system`、`E:\workspace\personal-kb-qa-system\docs\WikiVela-Codex独立研究.md` 与 `E:\workspace\WikiVela\data` 均未改动；本次实机验收全程在独立临时目录执行。

---

## 一、交付摘要与测试总览

本次交付完成了 `docs/NEON_V02.md` 要求的三大核心能力以及界面与中文表达统一：

1. **日常知识库工作台重构（参考 WeKnora 阅读顺序，采用维拉品牌与配色）**
   - 建立统一浅色左侧栏（`AppSidebar.tsx`）：品牌、`新对话`、`知识库`、`最近会话`，用户入口与`切换`按钮位于底部，窄屏自动折叠为抽屉。
   - 空库可从零启动：新增 `/api/v1/auth/bootstrap-status`、`/api/v1/auth/bootstrap`（仅在 0 用户时允许初始化，完成后返回 403）、`/api/v1/auth/users`（管理员新建同事账号）及命令行工具 `scripts/bootstrap_admin.py`，无需依赖演示数据。
   - 库内日常管理（`LibraryDetail.tsx`）：支持按文件名/标题搜索、处理状态筛选、多维排序、标签分类与编辑、不用模型的`库内搜索`、成员与实时撤权、`添加文档`批量导入、原地`更新`、版本记录查看；移除默认工作台的专项报销预填题、测试编号、固定申请日和无权限运维入口。
   - 桌面并排`查看原文`核对，窄屏（390×844）全屏展开原文并通过`返回原问题`/`返回文档列表`保留原位置；保留`检索预览`并用一句话说明当前仅展示检索到的原文摘录。
2. **多格式日常接入与稳定资料生命周期**
   - 新增 `backend/ingestion/document_parser.py`，在保留 `.md` 的基础上支持 UTF-8 `.txt`、可提取文字的 `.pdf`（1-based 页码定位）与 `.docx`（标题、段落与表格转 Markdown 表格，1-based 段落定位）；扫描图片型 PDF 无有效文字时明确标记解析失败并提示限制，禁止将空索引标为可用；`.pptx`/`.xlsx` 在格式清单中诚实标为 `planned` 并拦截说明。
   - 多文件批量导入（`POST /api/v1/spaces/{kb_id}/documents/batch-upload`）：逐文件隔离处理（单项失败不影响其余文件），支持失败项`重新解析`（含替换修复文件）。
   - 稳定文档身份（无显式文号时自动分配唯一 `DOC-XXXXXXXX`，不再以文件名/标题做跨库唯一键）：完整支持同名不同内容、重复上传检测、原地更新（新版本解析失败时原就绪版本继续可查；成功时原子切换 `is_active`）、防迟到旧任务覆盖（`attempt_token` + `StaleTaskError`）、删除彻底清理、不用模型的库内搜索及受同级 RBAC 保护的原文件下载（`GET /api/v1/versions/{version_id}/download`）。
3. **知识复用（回答编辑确认后沉淀为普通文档）**
   - 新增 `POST /api/v1/documents/from-answer` 与 `SaveAnswerModal.tsx`：允许具备写入权的管理员/空间管理员编辑回答标题、正文与标签，确认后保存回同来源知识库为普通可搜索、可更新的 Markdown 文档，自动附带 `## 参考来源`。
   - 服务端与前端双重拦截：禁止自动写入全员库；只读成员返回 403、跨知识库保存返回 403、无引用/无法确认来源范围返回 400（`CANNOT_VERIFY_SOURCE_SCOPE`），前端同步禁用并给出明确中文原因。

### 自动化验证结果汇总（最新一次完整复跑）

| 验证类别 | 执行命令 | 结果 | 性质说明 |
| --- | --- | --- | --- |
| 后端全量回归（含覆盖率） | `.\.venv\Scripts\python.exe -m pytest --cov=backend --cov-report=term-missing` | **35 passed**, 1 Starlette DeprecationWarning，总覆盖率 **87%**（耗时 53.07s） | **真实后端 HTTP + SQLite + 文件落盘**（含 v0.1 17 项 + Codex `test_generic_library.py` 10 项 + Codex `test_retrieval_evaluation.py` 4 项 + Neon v0.2 新增 4 项） |
| 前端 TypeScript 类型检查 | `npm run typecheck` (`tsc --noEmit`) | **0 errors** | 静态类型检查 |
| 前端单元测试（Vitest） | `npm test` (`vitest run`) | **8 passed (8)**，耗时 3.74s | **Mock Fetch 单元测试**（不代替真实前后端联通） |
| 前端生产构建 | `npm run build` (`tsc -b && vite build`) | **通过**（耗时 3.48s，产出 `dist/assets/index-RHb5Hc1V.js` 338.60 kB / gzip 97.10 kB） | 真实构建产物验证 |
| 真实浏览器端到端验收 | 独立临时目录空库启动 `run.py`（8100）+ `npm run dev`（3100），浏览器访问 `http://127.0.0.1:3100/` | **6 大流程全部通过，0 控制台/页面报错** | **真实浏览器 + 真实后端 + 真实 SQLite/文件**（桌面 1440×900 与窄屏 390×844） |

---

## 二、按需求对照的实测证据（Mock 与真实运行严格分列）

### A. 真实后端 HTTP / SQLite 实测证据（非 Mock）

| 需求项 | 实测用例与路径 | 关键断言结果 |
| --- | --- | --- |
| 空库启动、双身份创建、两批无关非演示资料（传感器 + 烘焙）、建库→批量导入→浏览→搜索→提问→看原文→更新→再问→撤权 | `tests/test_v02_everyday_kb.py::test_clean_empty_start_two_identities_two_domains_and_full_lifecycle` | 空库 `bootstrap-status` 为 `false` → 初始化管理员后再次调用返回 403；批量上传 MD/TXT/PDF/DOCX 全部就绪且保留行号/页码/段落定位；同事仅见授权库；更新 `CH-B`→`CH-D` 后新提问命中新版；撤权后库内搜索/原文件下载/引用直达均返回 403，旧会话自动脱敏隐藏 |
| 同名不同内容、重复上传、一项失败其余成功、扫描 PDF 拒标可用、单项重试、更新失败保旧版、防旧任务覆盖、删除清理 | `tests/test_v02_everyday_kb.py::test_same_filename_different_content_batch_partial_failure_retry_update_and_delete` | 同名 `notes.md` 不同内容获得独立 `doc_id` 共存；重复内容返回 409；批量上传 1 正常 + 1 空白扫描 PDF + 1 `.pptx` 返回 `ready=1, failed=1, rejected=1`；扫描 PDF 不建空索引，替换修复后重试成功；更新上传扫描 PDF 失败时旧版本仍可搜索和问答；过时 `attempt_token` 触发 `StaleTaskError` 拒绝覆盖；删除文档后搜索/下载/原文均不可访问 |
| 回答编辑保存为同库文档、再检索、再更新、权限与跨库拦截 | `tests/test_v02_everyday_kb.py::test_save_answer_as_document_permissions_scope_and_re_search` | 只读成员保存返回 403；管理员跨库保存到全员库返回 403；无依据拒答保存返回 400 `CANNOT_VERIFY_SOURCE_SCOPE`；编辑确认保存到同库成功，生成 `source_origin=saved_answer` 普通 Markdown（含 `## 参考来源`），立即可搜索、提问并支持原地更新 |
| v0.1 → v0.2 SQLite 增量升级保留旧数据 | `tests/test_v02_everyday_kb.py::test_v01_to_v02_sqlite_schema_incremental_upgrade_preserves_existing_data` | 构造真实 v0.1 建表结构并写入旧文档/版本/片段，经 `init_db()` 增量迁移后全部新列与新索引就位，旧记录无损且支持立即搜索与原地更新 |
| 旧专项场景与 Codex 通用问答/检索评测回归 | `tests/test_acceptance_12_scenarios.py`（6）、`tests/test_security_and_lifecycle.py`（10）、`tests/test_generic_rules_no_hardcoding.py`（1）、`tests/test_generic_library.py`（10）、`tests/test_retrieval_evaluation.py`（4） | **31/31 全部通过**，保持 `/api/v1/chat` 与 `/api/v1/chat/stream` 完全兼容 |

### B. 真实浏览器连接真实后端实测证据（独立空库目录，桌面 1440×900 + 窄屏 390×844）

- **启动隔离环境**：
  - 后端：`WIKIVELA_DATA_DIR=<临时空目录>` 下运行 `.\.venv\Scripts\python.exe run.py`（监听 `127.0.0.1:8100`，零演示数据，未触动 `E:\workspace\WikiVela\data`）。
  - 前端：`npm run dev`（监听 `127.0.0.1:3100`，经 Vite 代理直连真实后端）。
  - 宿主验证访问源：`http://127.0.0.1:3100`（无拦截、无控制台报错）。
- **实测覆盖的 6 大步骤与结果**：
  1. **空库首次引导与工作台（桌面 1440×900）**：打开首页展示`创建首个管理员账号`，创建 `owner_lin`（林工）后进入空`知识库`页，浅色侧栏完整显示品牌、`新对话`、`知识库`、`最近会话`与底部用户区，无演示数据与报销预填题。
  2. **多格式批量导入 + 单项失败与重新解析 + 筛选与库内搜索（桌面 1440×900）**：新建`工业传感器维护库`，一次选择 5 份非演示资料（`sensor_guide.md`、`daily_check.txt`、`xk900_manual.pdf`、`parts_table.docx`、`scanned_empty.pdf`）并附标签 `运维,手册`；结果 4 份`可用`、1 份`解析失败`（扫描 PDF 明确提示无文字）；对失败项点击`重新解析`并上传 `fixed_calibration.pdf` 后变为`可用`；文件名筛选、标签筛选、无结果提示`未找到相关资料，请换个关键词或选择其他知识库`、`23.5V` 命中 `daily_check.txt` 并桌面并排打开`查看原文`均通过。
  3. **第二知识库与第二真实成员账号**：新建`咖啡烘焙工艺库`并上传 `roast_curve.md`；在`工业传感器维护库`→`成员与权限`新建同事账号 `colleague_wu`（吴同事），仅授予`工业传感器维护库`的`只读成员`权限。
  4. **桌面并排溯源 + 回答编辑保存为文档**：在`工业传感器维护库`发起`新对话`，确认展示`检索预览 · 当前仅展示检索到的原文摘录`、按当前库动态生成的开场问题及底部输入框就近知识库选择器；提问 `E420 温度漂移告警怎么处理？` 命中 `CH-B`，展开`参考来源`并点击`查看原文`桌面并排显示；通过`保存为文档`弹窗将回答修改为《E420 告警快速处置卡》（追加 `OPS-E420`）并确认保存，回到库内见`来自回答`标记且`库内搜索`立即命中 `OPS-E420`。
  5. **只读成员视角 + 窄屏 390×844 原文核对与返回**：退出切换为 `colleague_wu`，确认登录页无硬编码演示按钮；首页仅可见`工业传感器维护库`（不可见`咖啡烘焙工艺库`，无管理入口）；提问后`保存为文档`按钮禁用并提示只读原因；切换视口至 **390×844**，点击`查看原文`全屏展开且清晰显示`返回原问题`按钮，点击返回后原对话内容与位置完整保留，全屏无横向溢出。
  6. **原地更新 → 再问 → 撤权 → 历史脱敏（桌面 1440×900）**：管理员将 `sensor_guide.md` 更新为 `sensor_guide_v2.md`（`v2.0` 改为 `CH-D`）；同事再次提问引用 `[1]`（《网关传感器巡检规范 v2.0》）已返回 `CH-D`；管理员在`成员与权限`点击`移除权限`后，同事重新登录看到`当前暂无可访问的知识库`，点击侧栏`最近会话`打开旧对话时确认历史回答已整条隐藏（`已隐藏 · 权限已变更，原内容已隐藏`，无任何原文泄露）。
  - **实机截图证据**：桌面 1440×900（库内检索并排原文、对话并排原文、撤权后历史脱敏态）与窄屏 390×844（查看原文与返回原问题）检查点截图均已留存并核验通过，无布局错位或横向溢出；最终工作台展示截图已统一收录于 `docs/workspace-images/`。

### C. 前端 Mock Fetch 单元测试证据（仅验证前端组件逻辑，不代替联调）

- 文件：`frontend/src/test/app.test.tsx`（8 项全通过）：
  1. `AnswerRenderer` 将 `[1]` 渲染为可点击原文引用并触发回调；
  2. `AppSidebar` 浅色侧栏包含品牌、`新对话`、`知识库`、`最近会话`与底部用户入口；
  3. `ChatWorkspace` 展示`检索预览`说明、按当前库真实文档动态生成开场问题、不含报销预填题/测试题号/固定日期，且空闲 65 秒零后台轮询；
  4. `ChatWorkspace` 所选库无文档时引导点击`添加文档`；
  5. `LoginPage` 空库展示首次初始化管理员引导，已初始化时不含演示账号快捷按钮；
  6. `LibrariesHome` 空库对管理员展示新建入口，对普通成员隐藏管理按钮；
  7. `ProvenanceDrawer` 收到 403 权限拒绝时显示可读中文提示并提供返回操作；
  8. `SaveAnswerModal` 预填正文时自动清理冗余 `[1]` 引用编号并展示目标库与参考出处。

---

## 三、未通过项、已修复的实测问题与未验证范围

### 1. 未通过项
- **0 项**（当前所有自动化测试与真实浏览器验收步骤均通过）。

### 2. 真实浏览器验收中发现并已顺手修复的细节问题
1. **账号切换残留前端库内筛选状态**：实机切换 `owner_lin` → `colleague_wu` 时发现 `App.tsx` 中 `libraryStates` 未在登录/退出时清空，导致后一位用户进入同库时沿用前一位用户的子标签和搜索框文本。**已修复**：`handleLogout` 与 `handleLoggedIn` 均重置 `libraryStates`；`LibraryDetail.tsx` 对非管理员访问 `members` 子标签自动回退到 `docs`。
2. **保存回答草稿带入原 `[1]` 编号**：实机将检索预览回答保存为文档并再次被检索时，原文中的字面 `[1]` 会被渲染成额外引用角标。**已修复**：`SaveAnswerModal.tsx` 预填正文时自动去除冗余 `[\d+]` 编号（真实出处仍完整写入 `## 参考来源`）。
   - *诚实说明*：以上 2 项修复是在 6 步真实浏览器实测完成后针对实测问题补上的小改动，已通过前端类型检查、8 项 Vitest 单测（含新增回归用例）和生产构建，未再重复跑完整 6 步浏览器流程，请 Codex 在最终联调中一并抽检。
3. **行为说明（非缺陷）**：用户手动点击`保存为文档`生成的 Markdown 文档是独立可编辑资料。当原始源文档被原地更新（例如 `CH-B` 更新为 `CH-D`）后，源文档本身会立即返回新版内容，但此前另存的快照文档仍保持独立内容，需用户按需更新或删除。

### 3. 未验证范围（明确标注，不作超出实测的承诺）
- **外部大模型真实生成能力**：当前本地未配置 `WIKIVELA_LLM_API_KEY`，仅验收了 `retrieval_preview`（检索预览）模式，大模型生成质量、流式首字延迟与幻觉率均为**未验证**。
- **神经语义向量模型**：`sentence_transformers`（如 `BAAI/bge-m3`）未安装启用，默认使用本地 BM25 + 字符 n-gram 混合检索；正式语义检索质量指标以 Codex 维护的离线评测为准。
- **大规模语料性能与高并发**：当前按授权范围实时构建 BM25 与计算相似度，适用于中小团队日常资料规模，大规模文档库性能**未验证**。
- **扫描件 OCR 与 `.pptx`/`.xlsx`**：当前不支持 OCR，扫描图片型 PDF 会明确拒标可用；`.pptx`/`.xlsx` 处于计划中状态。
- **下一轮工作台深化（`docs/NEXT_WORKSPACE.md`）**：按分工文档状态为“待启动”，本轮未提前实施。

---

## 四、本地启动方式（空库从零开始）

以下命令在项目根目录 `E:\workspace\WikiVela`（PowerShell）执行：

```powershell
# 1. 启动后端（指定独立空目录，不影响已有演示或现场数据）
$env:WIKIVELA_DATA_DIR = "./data/team_v02"
.\.venv\Scripts\python.exe run.py
```

首次启动空库后，有两种方式创建首个管理员账号：
- **方式 A（浏览器界面引导，推荐）**：启动前端后打开 `http://127.0.0.1:3100`，页面会自动进入“创建首个管理员账号”引导，提交后直接登录工作台。
- **方式 B（命令行初始化）**：
  ```powershell
  $env:WIKIVELA_DATA_DIR = "./data/team_v02"
  .\.venv\Scripts\python.exe -m scripts.bootstrap_admin --username owner --display-name "管理员"
  ```

```powershell
# 2. 另开终端启动前端
Set-Location E:\workspace\WikiVela\frontend
npm run dev
# 浏览器访问 http://127.0.0.1:3100
```

---

## 五、v0.1 → v0.2 数据升级与回退办法

### 1. 增量数据库变更（零破坏性建表，保留 v0.1 全部既有数据）

v0.2 在 `backend/storage/db.py` 的 `_apply_incremental_migrations()` 中通过 `PRAGMA table_info` 自动检测并按需增量执行 `ALTER TABLE ... ADD COLUMN` 与索引刷新，不重建表、不删除行，兼容 v0.1 的 `index_status` `CHECK` 约束：

- `documents` 新增：`tags_json TEXT NOT NULL DEFAULT '[]'`、`has_explicit_policy_code INTEGER NOT NULL DEFAULT 0`、`summary TEXT NOT NULL DEFAULT ''`
- `document_versions` 新增：`is_active INTEGER NOT NULL DEFAULT 1`、`location_unit TEXT NOT NULL DEFAULT 'line'`、`source_origin TEXT NOT NULL DEFAULT 'upload'`、`source_meta_json TEXT NOT NULL DEFAULT '{}'`、`attempt_token TEXT NOT NULL DEFAULT ''`、`superseded_by TEXT`
- `chunks` 新增：`page_number INTEGER`、`paragraph_start INTEGER`、`paragraph_end INTEGER`
- 索引调整：重建唯一部分索引 `idx_versions_kb_sha_ready` 为 `(kb_id, content_sha256) WHERE index_status = 'ready' AND is_active = 1`，新增 `idx_versions_kb_active_status`

该迁移路径已通过 `tests/test_v02_everyday_kb.py::test_v01_to_v02_sqlite_schema_incremental_upgrade_preserves_existing_data` 实测验证。

### 2. 生产/现场升级操作步骤

```powershell
# Step 1：停止当前运行的 v0.1 后端进程
# Step 2：备份数据目录（假设数据目录为 $DATA_DIR，例如 E:\workspace\WikiVela\data）
$DATA_DIR = "E:\workspace\WikiVela\data"
$BACKUP_DIR = "E:\workspace\WikiVela\backups\v01_before_v02_$(Get-Date -Format 'yyyyMMdd_HHmmss')"
New-Item -ItemType Directory -Force -Path $BACKUP_DIR | Out-Null
Copy-Item -Path "$DATA_DIR\wikivela.db*" -Destination $BACKUP_DIR -Force
Copy-Item -Path "$DATA_DIR\uploads" -Destination "$BACKUP_DIR\uploads" -Recurse -Force

# Step 3：安装 v0.2 新增依赖（pypdf / python-docx）
Set-Location E:\workspace\WikiVela
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# Step 4：启动 v0.2 后端，应用启动时自动完成幂等增量迁移
$env:WIKIVELA_DATA_DIR = $DATA_DIR
.\.venv\Scripts\python.exe run.py
```

### 3. 异常回退办法

如需回退到 v0.1（例如 `8bbf325`）：

```powershell
# Step 1：停止 v0.2 后端进程
# Step 2：恢复升级前备份的数据库与上传文件（避免 v0.2 新增的 PDF/DOCX 与新列引起旧版不兼容）
$DATA_DIR = "E:\workspace\WikiVela\data"
$BACKUP_DIR = "<上面生成的备份目录路径>"
Remove-Item -Path "$DATA_DIR\wikivela.db*" -Force -ErrorAction SilentlyContinue
Copy-Item -Path "$BACKUP_DIR\wikivela.db*" -Destination $DATA_DIR -Force
Remove-Item -Path "$DATA_DIR\uploads" -Recurse -Force -ErrorAction SilentlyContinue
Copy-Item -Path "$BACKUP_DIR\uploads" -Destination "$DATA_DIR\uploads" -Recurse -Force

# Step 3：切回 v0.1 代码并重启后端与前端
```

---

## 六、本轮改动清单与协作边界确认

### Neon 本轮负责的改动文件
- **后端依赖与配置**：`requirements.txt`、`backend/core/config.py`（保留 Codex 删除的 `context_dedup_threshold`）、`backend/core/deps.py`
- **多格式解析与存储**：`backend/ingestion/document_parser.py`（新增）、`backend/ingestion/markdown_parser.py`、`backend/storage/db.py`、`backend/storage/document_repo.py`、`backend/storage/space_repo.py`、`backend/storage/auth_repo.py`
- **认证、文档接口与脚本**：`backend/schemas/auth.py`、`backend/schemas/document.py`、`backend/services/auth_service.py`、`backend/services/document_service.py`、`backend/api/auth.py`、`backend/api/documents.py`、`scripts/bootstrap_admin.py`（新增）
- **前端工作台（登录之后）与测试**：`frontend/src/App.tsx`、`frontend/src/components/AppSidebar.tsx`（新增，替代已删除的 `TopNav.tsx` 与 `GovernancePanel.tsx`）、`frontend/src/components/LibrariesHome.tsx`（新增）、`frontend/src/components/LibraryDetail.tsx`（新增）、`frontend/src/components/SaveAnswerModal.tsx`（新增）、`frontend/src/components/AnswerRenderer.tsx`、`frontend/src/components/ProvenanceDrawer.tsx`、`frontend/src/test/app.test.tsx`
- **后端 v0.2 验收与升级测试及报告**：`tests/test_v02_everyday_kb.py`（新增）、`tests/test_security_and_lifecycle.py`（仅更新格式清单断言以匹配 v0.2 支持 `.md/.txt/.pdf/.docx`）、`docs/V02_HANDOFF_REPORT.md`（本报告）

### 完整保留的 Codex 归属/并行文件（未覆盖）
- `backend/services/qa_service.py`、`backend/qa/*`、`backend/retrieval/*`、`backend/ingestion/embeddings.py`、`backend/api/chat.py`、`backend/schemas/qa.py`
- `README.md`、`frontend/public/wikivela.svg`、`frontend/src/components/LoginPage.tsx`、`frontend/src/components/DocumentScope.tsx`、`frontend/src/components/ChatWorkspace.tsx`（保留 Codex 并行接入的指定文档与范围提示改动）、`frontend/src/types.ts`、`frontend/src/lib/api.ts`
- `tests/test_generic_library.py`、`tests/test_retrieval_evaluation.py`、`samples/retrieval.json`、`scripts/evaluate_retrieval.py`、`docs/NEXT_WORKSPACE.md`
