# WikiVela v0.4 ｜ 团队 Wiki 前端交付与实测报告（Neon）

> 对应计划：[docs/V04_PLAN.md](./V04_PLAN.md) ｜ M0 基线：[docs/V04_NEON_BASELINE.md](./V04_NEON_BASELINE.md)  
> 联调状态：已与 Codex 并行落地的 v0.4 后端（`backend/api/wiki.py`、`backend/services/wiki.py`）及共享前端契约（`frontend/src/types.ts`、`frontend/src/lib/api.ts`）完成真实前后端全链路联调。  
> 边界与安全：**未执行 `git commit` 或 `git push`**；零修改任何 Codex 负责文件（`backend/*`、`scripts/*`、`tests/*.py`、`frontend/src/types.ts`、`frontend/src/lib/api.ts`、`ChatWorkspace.tsx`、`README.md`）；未读取密钥、未改动正式数据目录 `E:\workspace\WikiVela\data` 或原项目 `E:\workspace\personal-kb-qa-system`。

---

## 1. 本轮新增与修改文件（仅 Neon 边界）

| 文件 | 类型 | 职责与核心能力 |
| :--- | :--- | :--- |
| `docs/V04_NEON_BASELINE.md` | 新增 | 记录 M0 从原始资料到人工整理的工作流基线、Wiki 页签入口、空状态、桌面/移动端阅读布局及 8 项接口适配约定。 |
| `frontend/src/components/wiki/wikiClient.ts` | 新增 | 薄适配层：直接复用 Codex 写入的 `frontend/src/types.ts` 与 `frontend/src/lib/api.ts` 8 个 Wiki 方法，提供越界引用校验 `validateWikiCitations`、同文档多片段合并 `groupWikiSources` 与未接通判定。 |
| `frontend/src/components/wiki/WikiSourcePicker.tsx` | 新增 | 同库来源证据选择器：复用 `api.listDocumentChunks` 分页浏览当前知识库就绪文档分块，支持一键「添加来源」、插入 `[n]` 引用标记与移除，禁止跨库引证。 |
| `frontend/src/components/wiki/WikiDiffPreview.tsx` | 新增 | 轻量逐行 LCS 差异预览组件（零额外依赖）：对比标题、摘要与 Markdown 正文增删行，供发布前核对与历史版本对比复用。 |
| `frontend/src/components/wiki/WikiRevisionsPanel.tsx` | 新增 | 修订历史面板：展示不可变修订列表（`r1`、`r2`…），支持与当前版本差异对比及「恢复为新草稿」（来源失效修订严格阻断正文展示）。 |
| `frontend/src/components/wiki/WikiEditor.tsx` | 新增 | Wiki 编辑器（M1+M2+M3）：支持无模型纯手工 Markdown 撰写与实时预览（复用 `AnswerRenderer` 安全渲染）、同库来源选择与相关页关联、发布前差异预览与越界引用阻断、`409` 并发冲突保留本地草稿不覆盖新版、可选按需模型起草前范围/费用确认 + 可取消/失败保留手稿 + 人工核对勾选闸门。 |
| `frontend/src/components/wiki/WikiWorkspace.tsx` | 新增 | 团队 Wiki 主工作台：桌面 272px 目录 + 阅读双栏、窄屏单列切换（「← 返回主题目录」）；支持标题搜索、管理员状态筛选与「查看受影响页面」待复核横幅；普通只读成员隐藏草稿与全部写操作；来源删除/失权（`status: "blocked"`）严格阻断正文、摘要与预览；点击 `[n]` 或合并出处卡片跳转 `ProvenanceDrawer` 且关闭后回到原阅读位置。 |
| `frontend/src/components/LibraryDetail.tsx` | 修改 | 在知识库顶栏加入「Wiki」页签，懒加载挂载 `WikiWorkspace` 并将 `ProvenanceDrawer` 窄屏返回文案适配为「返回 Wiki」。 |
| `frontend/src/App.tsx` | 修改 | 向 `LibraryDetail` 透传 `modelConfigured={Boolean(health?.llm_configured)}`（零额外请求）。 |
| `frontend/src/test/wiki.test.tsx` | 新增 | 5 组覆盖 W01–W05 的组件与交互单测（Mock 适配层）。 |

---

## 2. 自动化测试与构建结果

### 2.1 前端检查、单测与生产构建
- `npm run typecheck`（`tsc --noEmit`）：**通过（0 错误）**
- `npm test`（`vitest run`）：**4 个测试文件 / 22 项全部通过**
  - `src/test/reading.test.tsx`：1 passed
  - `src/test/workspace-search.test.tsx`：1 passed
  - `src/test/wiki.test.tsx`：5 passed（覆盖 W01–W05：未接通提示、空库角色差异、多源合并出处与表格引用、草稿隐藏与受限来源阻断、待复核影响、409 冲突草稿保留、越界引用阻断、历史对比与恢复、模型起草范围/费用确认与失败保留手稿）
  - `src/test/app.test.tsx`：15 passed
- `npm run build`（`tsc -b && vite build`）：**构建成功且零告警（4.27s，`WikiWorkspace` 独立拆包 54.52 kB，`AnswerRenderer` 170.04 kB，主包 412.46 kB）**

### 2.2 后端回归测试
- `.\.venv\Scripts\python.exe -m pytest -q`：**67 passed, 1 warning（59.73s）**，含 `tests/test_v03.py` 与 Codex 新落地的 `tests/test_wiki.py`。

---

## 3. 真实浏览器全链路实测（独立临时数据 `scratch/v04_e2e_data`，无密钥）

- **测试环境**：隔离后端 `http://127.0.0.1:8100`（全部外部 API Key 环境变量清空，真实连接 `backend/api/wiki.py` 与 SQLite），前端 Vite `http://127.0.0.1:3100`。
- **主机校验通过的截图证据（`http://127.0.0.1:3100`）**：
  1. **桌面端 1366×820 — 团队 Wiki 双栏目录、跨文档引用发布与原文溯源**：  
     `C:/Users/Administrator/.gemini/antigravity/brain/1ab5461d-3aea-4294-911c-2ceadf617f86/browser_evidence/cafb8d0f-3a84-43bc-af62-52b8b315d915/final_step_32.png`
     - 验证管理员 `owner_lin` 进入空 Wiki 呈现「这个知识库还没有主题页」与「新建首篇主题页」；在**无模型**环境下纯手工选取同库两份不同文档（`激光打印与集群设备运维手册` MD + `硬件保修与现场响应政策` PDF）的分块，编写含 GFM 表格和 `[1]`/`[2]` 引用的 Markdown，经「阅读预览」与「发布前差异核对（`+9 行`）」后成功发布（`POST /api/v1/wiki/drafts` `200` + `POST /api/v1/wiki/pages/.../publish` `200`）。
     - 连续创建第 2 篇已发布页（`硬件备件签收与工单闭环`，勾选关联第 1 篇为相关页面）与第 3 篇仅保存草稿页（`内部未发布排障草稿`），验证相关页面跳转与点击 `[1]` 弹出 `ProvenanceDrawer` 并关闭返回原阅读视图。
  2. **桌面端 1366×820 — 普通只读成员权限隔离 + 修订更新、差异与历史对比**：
     - 切换至只读成员 `member_zhou`：目录仅显示 2 篇已发布页，`内部未发布排障草稿` 不可见（`count = 0`）；无「新建」「编辑」「历史」按钮；点击 `[2]` 正常打开 `ProvenanceDrawer` 查验 PDF 原文。
     - 切回管理员 `owner_lin`：编辑第 1 篇新增 1 行 -> 差异核对精准显示 `已发布版本 r1 → 当前草稿（+1 行）` -> 发布生成 `r2` -> 打开「历史」（`GET .../revisions` `200`）验证 `r2`/`r1` 列表及点击「对比」展示 `历史修订 r1 → 当前版本 r2`。
  3. **移动端 390×844 — 单列目录/阅读切换与表格零溢出**：  
     `C:/Users/Administrator/.gemini/antigravity/brain/1ab5461d-3aea-4294-911c-2ceadf617f86/browser_evidence/cafb8d0f-3a84-43bc-af62-52b8b315d915/final_step_59.png`
     - 验证 `← 返回主题目录` 切换单列目录与正文阅读，`html`/`body` 宽度严格 `390px` 零横向溢出，Markdown 表格完整约束在 `.wv-table` 容器内（`344px`），全程 0 控制台错误。

---

## 4. 未验证项（如实声明）

1. **W05 真实外部模型按需生成草稿（真实 API 耗时、费用与纠错对比未实测）**：本轮按安全要求未配置或读取任何真实 LLM API Key，故真实浏览器仅验证了无模型环境下的纯手工创建、编辑、差异发布与历史对比路径；模型启用后的「发送范围/费用确认 -> 取消/失败保留手稿 -> 人工勾选核对闸门」逻辑已通过 `wiki.test.tsx` 单测（Mock 适配层）验证，真实模型生成效果需在配置有效密钥的验收阶段补测。
2. **源文档在线替换触发 `待复核` 及源文档删除触发 `blocked` 的浏览器实测**：已通过 Codex 后端 `tests/test_wiki.py` 与前端 `wiki.test.tsx`（W03）双侧单测覆盖；浏览器实测已覆盖真实建页、发布、修订、历史对比、草稿隔离与原文溯源，建议在合并前验收时顺带做一次浏览器端替换/删除源文档复核。
3. **本轮未提交与未推送**：所有改动保留在工作区，等待统一审查与授权。
