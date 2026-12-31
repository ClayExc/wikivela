# WikiVela v0.3 前端交付与实测报告（Neon）

> 基线提交：`34aa61a`（`main`）+ Codex 并行落地之 v0.3 后端与前端共享契约（`frontend/src/types.ts`、`frontend/src/lib/api.ts`、`backend/api/diagnostics.py`、`backend/services/model_settings.py`）  
> 状态：**本轮未执行 `git commit` 或 `git push`**；未改动任何 Codex 负责文件、未读取密钥、未改动正式数据目录 `E:\workspace\WikiVela\data` 或原项目 `E:\workspace\personal-kb-qa-system`。

---

## 1. M0 操作基线记录（改造前）

在 v0.3 前端开发前记录的真实操作缺口如下：

1. **模型配置与试连不可见**：侧栏仅有「新对话」「查找文档」「知识库」，没有「模型设置」入口；管理员无法在页面查看当前生效对话模型/检索预览模式、可用服务商及服务端 `base_url` / 密钥预配状态，也无法试连、切换或恢复配置。
2. **文档分块不可排查**：资料详情页仅提供「查看原文 / 更新 / 版本 / 删除」，无法直接查看某个版本切分后的分块列表（索引序号、定位标签、章节路径、摘要），也无法区分就绪版本与解析失败版本的分块状态。
3. **检索排序与降级不可见**：知识库详情页仅有面向普通用户的「库内搜索」，知识库管理员缺少「检索检查」工具，无法查看 `effective_query`、BM25 / 向量 / 综合分候选排名、词元缓存命中、降级原因，也无法在调整文档后一键复测原问题。
4. **M0 自动化基线**：`tsc --noEmit` 0 错误，Vitest 3 个测试文件 / 12 项用例通过。

---

## 2. 本轮完成的前端交付（文件边界严格合规）

Neon 仅新增或修改以下 7 个前端源码/测试文件及本报告，**零修改** `backend/*`、`scripts/*`、`tests/*.py`、`frontend/src/types.ts`、`frontend/src/lib/api.ts`、`ChatWorkspace.tsx`、`AnswerRenderer.tsx`、`ProvenanceDrawer.tsx`、`DocumentScope.tsx`、`WorkspaceSearch.tsx`、`LoginPage.tsx`、`README.md`：

| 文件 | 类型 | 核心能力 |
| :--- | :--- | :--- |
| `frontend/src/components/ModelSettingsPage.tsx` | 新增 | 系统管理员专属「模型设置」页：展示当前生效对话服务（配置模式/来源/版本 `revision`/服务端密钥预配状态）；按服务端允许的服务商下拉选择并输入模型 ID，展示目标 `base_url`、是否已配服务端密钥与试连费用提示（网页端不收集、不回显明文密钥）；试连通过后 5 分钟内可启用，编辑表单立即作废上次试连；支持按 `revision` 恢复上次配置；只读展示向量模型后端/模型标识/本地或远程状态与 `incompatible_chunks` 告警；非管理员阻断访问且不发起配置请求；未接通/失败/409 冲突均保持当前配置不变并诚实提示。 |
| `frontend/src/components/DocumentChunksDrawer.tsx` | 新增 | 440px 桌面侧栏 / 移动端全屏只读分块预览抽屉：从 `cursor=0` 起分页调用 `listDocumentChunks` 直至 `next_cursor === null`，逐段展示 `#序号`、定位标签、章节路径与摘录，点击「查看原文」直接跳转 `ProvenanceDrawer`；非 `ready`（如解析失败/处理中）版本不展示误导性空白分块，明确给出失败原因与「重新解析」快捷入口；支持 403/404/错误重试。 |
| `frontend/src/components/RetrievalInspector.tsx` | 新增 | 知识库管理员专属「检索检查」面板：复用 `kbIds`（非空）与可选文档限定（不限定时省略 `document_ids`）、可选生效日期 `applyDate`；远程向量模式顶部提示可能产生调用；展示命中状态、检索改写 `effective_query`、总耗时 / BM25 / 向量耗时、`token_cache_hits`、降级告警 `degradation`、`missing_topics`、最终采用片段与带局部横向滚动（`overflow-x-auto`）的候选排序明细表；支持「查看原文」跳转 `ProvenanceDrawer`、「返回文档列表修改资料」与「用原问题复测」（切页保留查询与范围）。 |
| `frontend/src/components/LibraryDetail.tsx` | 修改 | 集成只读「分块」按钮（文档列表行与版本历史行，覆盖就绪与失败版本）和 `<DocumentChunksDrawer />`；增加管理员专属「检索检查」下划线页签（普通只读成员隐藏且强制回落至「文档」页签）并持久化 `inspectState` 跨页签状态。 |
| `frontend/src/components/AppSidebar.tsx` | 修改 | 在展开态侧栏、64px 折叠态 rail 及移动端抽屉中增加仅系统管理员可见的「模型设置」入口。 |
| `frontend/src/App.tsx` | 修改 | 接入 `activeTab = "models"` 路由、`ModelSettingsPage`、移动端顶栏标题，并将 `manageableSpaces` 与 `embeddingRemote` 透传至 `LibraryDetail`。 |
| `frontend/src/test/app.test.tsx` | 修改 | 新增 5 组 v0.3 组件与权限单元测试（Mock Fetch）：管理员侧栏入口隔离、`ModelSettingsPage` 权限阻断 + 试连/编辑作废/启用/恢复/不兼容分块告警、`DocumentChunksDrawer` 游标分页 + 原文跳转 + 失败版本处理、`RetrievalInspector` 省略 `document_ids` + 降级提示 + 候选排序表 + 原文跳转、`LibraryDetail` 只读成员与管理员页签隔离。 |

视觉样式严格沿用现有墨蓝主题（`--wv-accent: #233d70`）及 `--wv-*` 字体排版体系。

---

## 3. 测试与验证结果（严格区分单测与真实浏览器实测）

### 3.1 前端静态检查、组件单测（Mock Fetch）与生产构建

- `npm run typecheck`（`tsc --noEmit`）：**通过（0 错误）**
- `npm test`（`vitest run`）：**3 个测试文件全部通过，17 / 17 项用例通过**
  - `src/test/reading.test.tsx`：1 passed
  - `src/test/workspace-search.test.tsx`：1 passed
  - `src/test/app.test.tsx`：15 passed（含新增 5 项 v0.3 用例）
- `npm run build`（`tsc -b && vite build`）：**构建成功（4.55s，`dist/assets/index-Y30SEV0e.css` 49.10 kB、`dist/assets/index-ClfIaCHU.js` 410.43 kB）**

### 3.2 后端回归测试（本地独立运行）

- `.\.venv\Scripts\python.exe -m pytest -q`：**63 passed, 1 warning（53.82s）**，含 Codex 落地之 `tests/test_v03.py`。

### 3.3 真实浏览器全链路实测（独立临时测试数据，无密钥）

- **测试环境**：使用独立临时目录 `scratch/v03_e2e_data` 种子数据（含系统管理员 `owner_lin`、普通只读成员 `member_zhou`、2 个受限知识库「设备运维中心」「财务制度库」，以及 `.md`（25 段用于真实分页）、`.txt`、文字型 `.pdf`、`.docx`、扫描件失败 `.pdf` 共 6 份合成文档），后端运行于 `http://127.0.0.1:8100`（所有模型 API Key 环境变量均清空），前端 Vite 运行于 `http://127.0.0.1:3100`。
- **主机校验通过的截图证据（均来自真实浏览器访问 `http://127.0.0.1:3100`）**：
  1. **桌面端 1366×820 — 管理员「模型设置」与无密钥试连失败恢复**：  
     `C:/Users/Administrator/.gemini/antigravity/brain/1ab5461d-3aea-4294-911c-2ceadf617f86/browser_evidence/86f0a8f6-233a-4fac-8053-d2b9bef978b1/final_step_14.png`
     - 验证 `GET /api/v1/models/settings` 与 `GET /api/v1/models/providers` 返回 `200 OK`；列出全部 11 个服务端允许的服务商；选择 DeepSeek 输入 `deepseek-chat` 展示目标地址 `https://api.deepseek.com/v1` 及「服务端未配置该服务商凭据」；页面仅有 2 个表单项，无明文 API Key 输入框。
     - 点击「试连」后 `POST /api/v1/models/test` 返回 `400`，页面顶部清晰展示「试连失败，当前生效配置未受影响 / 此服务缺少地址或凭据，请联系部署管理员」，「启用配置」保持禁用，当前生效状态保持「检索预览模式（未启用对话模型）」。
     - 底部只读展示向量后端 `ngram_cosine`、模型标识 `ngram-v1`、本地向量计算及不兼容分块数 `0 段`。
  2. **桌面端 1366×820 — 管理员「检索检查」冷启动与复测缓存命中**：  
     `C:/Users/Administrator/.gemini/antigravity/brain/1ab5461d-3aea-4294-911c-2ceadf617f86/browser_evidence/86f0a8f6-233a-4fac-8053-d2b9bef978b1/final_step_38.png`
     - 首次运行 `E-42 定影组件告警怎么排查`：`POST /api/v1/retrieval/inspect` 返回 `200 OK`，命中 MD / DOCX / PDF 共 5 条最终采用片段及前 18 项候选排序明细（BM25 / 向量 / 综合分），总耗时 `1036.28 ms`、`词元缓存命中：0`。
     - 点击候选行「查看原文」正常打开 `ProvenanceDrawer` 定位到原文段落；点击「返回文档列表修改资料」再切回「检索检查」后查询词保留，点击复测后总耗时降至 `20.47 ms`、`词元缓存命中：30`，并展示「用原问题复测」。
  3. **桌面端 — 文档分块游标分页与失败文档状态**：
     - 对 25 段的 `激光打印与集群设备运维手册`（MD）点击「分块」：`GET .../chunks?cursor=0` 返回 20 段并显示「已显示 20 / 25 段」与「加载更多分块」；点击后 `GET .../chunks?cursor=20` 加载余下 5 段，更新为「已显示 25 / 25 段」且加载按钮消失；点击 `#22` 的「查看原文」精准打开 `ProvenanceDrawer` 原文第 22 章。
     - 对解析失败的 `扫描版旧设备说明书`（PDF）点击「分块」：明确展示「当前版本解析失败，尚未生成可用分块」、扫描件不支持 OCR 原因与「重新解析」按钮，无误导性空分块列表。
  4. **桌面端 — 普通只读成员权限隔离与多格式分块预览**：  
     `C:/Users/Administrator/.gemini/antigravity/brain/1ab5461d-3aea-4294-911c-2ceadf617f86/browser_evidence/86f0a8f6-233a-4fac-8053-d2b9bef978b1/final_step_55.png`（初测）  
     `C:/Users/Administrator/.gemini/antigravity/brain/1ab5461d-3aea-4294-911c-2ceadf617f86/browser_evidence/86f0a8f6-233a-4fac-8053-d2b9bef978b1/final_step_85.png`（抽屉宽度优化复测）
     - 登录普通成员 `member_zhou`：侧栏无「模型设置」、首页不可见未授权的「财务制度库」、进入「设备运维中心」后无「检索检查」「成员与权限」与「添加文档」，可正常打开 DOCX 与 PDF 的只读分块预览（`200 OK`）。
     - **实测发现并已修复的问题**：初测截图 `final_step_55.png` 显示 `DocumentChunksDrawer` 在桌面 1280px 宽度下作为弹性项偏宽导致中间文档标题竖排换行；已将其改为与 `ProvenanceDrawer` 一致的固定 `lg:w-[440px] shrink-0` 侧栏抽屉（移动端 `fixed inset-0 z-40` 全屏抽屉），复测 `final_step_85.png` 确认 1366×820 下三栏比例为 `256px + 670px + 440px`，文档标题单行清晰无挤压。
  5. **移动端 390×844 — 响应式布局与局部横向滚动**：  
     `C:/Users/Administrator/.gemini/antigravity/brain/1ab5461d-3aea-4294-911c-2ceadf617f86/browser_evidence/86f0a8f6-233a-4fac-8053-d2b9bef978b1/final_step_75.png`
     - 验证移动端汉堡菜单抽屉切换至「模型设置」、知识库「分块预览」全屏抽屉与「检索检查」结果页，`html`/`body` 宽度均为 `390px`，零整页横向溢出；「候选排序明细」表格（`611.6px`）在 `344px` `overflow-x-auto` 容器内局部横向滚动。

---

## 4. 未完成 / 未验证项（如实声明）

1. **真实外部 LLM 试连成功 -> 启用 -> 回答 -> 恢复配置（真实网络环境未验证）**：本轮按安全要求未读取任何真实 API Key，因此真实浏览器仅实测了「无密钥试连失败与当前配置不受影响」路径；「试连成功 -> 编辑作废 -> 启用 -> 恢复上次配置」完整状态机已在前端 Vitest 单测（Mock Fetch）与 Codex 后端 `tests/test_v03.py` 中覆盖，待部署环境配置有效服务商密钥后由验收阶段做一次真实外部模型端到端复核。
2. **远程向量模型（`embedding_remote: true`）与 `incompatible_chunks > 0` 真实后端联调（未实测）**：隔离测试环境采用默认本地 `ngram_cosine` 向量后端（`incompatible_chunks = 0`），两类告警横幅的 UI 渲染与交互已通过 Vitest 单测验证，尚未在真实切换外部向量编码器的数据库上实测。
3. **本轮未提交与未推送**：所有改动留在工作区，待统一审查与验收后再决定提交。
