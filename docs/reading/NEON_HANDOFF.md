# WikiVela（维拉）视觉体验统一与阅读体验升级｜Neon 交接报告

- **任务依据**：`docs/reading/START.md` 与 `docs/reading/WikiVela-Type.html`
- **开发目录**：`E:\workspace\WikiVela`（基线 `main` `b48205e`，完整保留 Codex 并行改动，本轮未执行 `git commit` 或 `git push`）
- **参考与独立实现**：调研了腾讯 WeKnora v0.9.3 的字号策略、主题变量与知识库列表层次，在 WikiVela 现有架构与品牌体系下独立重构，未复制任何源码或资产。

---

## 一、全局设计规范与共享变量落地（`frontend/src/index.css`）

已率先落地双方共享 CSS 变量（字号全部采用 `rem`，行高统一 `-line` 后缀），并与 Codex 的 `frontend/src/components/reading.css` 无缝衔接；同时保留了并行更新的 `vela-*` 墨蓝品牌强调色变量：

| 变量名 | 值（rem / px） | 行高变量 | 用途 |
| --- | --- | --- | --- |
| `--wv-title` | `1.5rem` (24px) | `--wv-title-line: 2rem` (32px) | 页面主标题（`h1`） |
| `--wv-heading` | `1rem` (16px) | `--wv-heading-line: 1.5rem` (24px) | 分组标题、知识库名称 |
| `--wv-ui` | `0.875rem` (14px) | `--wv-ui-line: 1.375rem` (22px) | 导航、文档行、按钮、输入框、标签页 |
| `--wv-meta` | `0.8125rem` (13px) | `--wv-meta-line: 1.25rem` (20px) | 日期、来源、文档计数、次要状态 |
| `--wv-reading` | `1rem` (16px) | `--wv-reading-line: 1.75rem` (28px) | 对话正文、原文阅读、输入正文 |

### 字体栈与本机实际渲染字体核对
- **定义字体栈**：`--wv-font-sans: "Inter", "Segoe UI", "Noto Sans SC", "Noto Sans CJK SC", "PingFang SC", "Microsoft YaHei", sans-serif`；所有 `button / input / select / textarea` 统一 `font-family: inherit`，无联网字体加载，无字体文件打包。
- **Windows 本机字体核对结果**：本机系统未安装 `Inter`，已安装 **`Segoe UI`**、**`Noto Sans SC`**（含 Regular/Medium/Light/Black）、**`Source Han Sans SC`** 与 **`Microsoft YaHei`**。因此本机 Chrome 中拉丁字符与数字回退至 **`Segoe UI`**，中文正文与界面文字命中 **`Noto Sans SC`**；在未安装 Noto Sans SC 的 Windows 设备回退至 **`Microsoft YaHei`**，macOS 回退至 **`PingFang SC`**。
- **组件基元分层**：`.wv-title`、`.wv-heading`、`.wv-ui`、`.wv-meta`、`.wv-reading`、`.wv-btn-primary`、`.wv-btn-secondary`、`.wv-btn-ghost`、`.wv-input` 统一置于 `@layer components`，保证 Tailwind v4 响应式工具类（如 `hidden md:inline-flex`）优先生效。

---

## 二、页面优化要点（改前 vs 改后）

1. **统一侧栏（`AppSidebar.tsx`）**
   - 清理 `查找文档` 与 `知识库` 的多层嵌套边框，改用浅灰底色 + 14px 清晰行高（`min-h-[40px]`）+ 仅在主动作`新对话`和当前激活页使用强调色。
   - 底部账户区与`最近会话`字号统一提升至 `14px / 13px`，消除原先过淡的 `11px` / `#94a3b8` 文字。
2. **首页、最近更新与知识库卡片（`LibrariesHome.tsx`、`RecentDocumentsList.tsx`、`LibraryCard.tsx`、`workspaceVisuals.ts`）**
   - `h1` 提升至 `24px / 32px`，`最近更新` 与 `全部知识库` 提升至 `16px / 24px`，移除顶栏冗余副标题与`点击打开原文`装饰说明。
   - `最近更新` 取消外层圆角大框，直接铺在白底上以细分隔线呈现（行高 `52–59px`），桌面展示 `所属库 · 相对时间`，移动端在标题下方清晰标注 `所属库 · 时间` 以区分同名文档，`查看原文` 常显且无边框堆叠。
   - `LibraryCard` 移除卡片内部横线与`受限/共享`灰胶囊，整合到清晰 `13px` 元信息行；主动作`进入知识库`与次动作`在本库提问`层级分明；空简介不显示占位语；扩展为 8 组带雪崩哈希的稳定浅色图标配色。
3. **知识库详情、上传与成员管理（`LibraryDetail.tsx`）**
   - 清理面包屑与主标题重复显示库名的问题（顶部保留简洁 `← 知识库` 返回链接 + 单一 `24px` `h1`）。
   - 明确主次按钮层级（管理者视图：`添加文档` 主强调 + `新对话` 次按钮；只读视图：`新对话` 主强调），下划线子标签升级至 `14px`。
   - 文档列表统一为细分隔线紧凑行（`52px+` 节奏），操作按钮（`查看原文`、`更新`、`版本`、`删除`）改用无重边框 `14px` 轻按钮并常显；移动端（`< 768px`）自动将操作栏堆叠至文档信息下方，彻底消除长标题挤压。
   - 批量导入、原地更新、重新解析、版本记录与成员管理表单统一采用 `wv-input` / `wv-btn-*` 视觉体系与 `13px` 清晰辅助说明。

---

## 三、测试与真实浏览器实测结果（Mock 与真实运行分列）

| 验证项 | 命令 / 场景 | 结果 | 性质 |
| --- | --- | --- | --- |
| 后端全量回归 | `.\.venv\Scripts\python.exe -m pytest -q` | **59 passed**（49.17s，含 Codex 新增 `tests/test_integrations.py` 22 项及既有 37 项） | 真实后端 + SQLite |
| 前端 TypeScript 检查 | `npm run typecheck` (`tsc --noEmit`) | **0 errors** | 静态类型检查 |
| 前端单元测试 | `npm test` (`vitest run`) | **3 个测试文件、12 passed (12)**（`reading.test.tsx` + `workspace-search.test.tsx` + `app.test.tsx`） | Mock Fetch / 夹具 |
| 前端生产构建 | `npm run build` (`tsc -b && vite build`) | **通过**（4.25s，产出 `index-*.css` 47.53 kB、`AnswerRenderer-*.js` 170.04 kB、`index-*.js` 367.04 kB） | 生产构建产物 |
| 真实浏览器改前/改后对比验收 | 同一独立合成数据集（`owner_lin` 3 库、`member_one` 1 库、`member_zero` 0 库），实测 `1366×820`、`1093×656`（Windows 125% 逻辑视口）与 `390×844` | **全部核心检查点通过**，0 横向溢出，0 控制台异常 | 真实浏览器 + 真实后端 |

### 实测发现并立即修复的问题
1. **移动端首页重复`查找文档`按钮**：初测发现未分层的 `.wv-btn-secondary { display: inline-flex }` 覆盖了 Tailwind 的 `hidden md:inline-flex`。**已修复**：将所有 `.wv-*` 基元放入 `@layer components`，复测 `390×844` 仅保留顶栏放大镜搜索入口。
2. **移动端详情页标题与文档名挤压**：初测发现 `flex-wrap` 在 `390px` 宽下将 `<h1>` 压窄为 `66px`、文档标题压窄为 `38.9px`。**已修复**：顶栏改为 `flex-col sm:flex-row`，文档行改为 `flex-col md:flex-row`，复测 `390×844` 下 `<h1>` 宽 `296×32px`、长文档名宽 `344×44px` 正常 2 行折行、操作栏整齐位于下方、零横向溢出。

### 实测观察与未验证范围
- **未验证范围**：外部大模型真实生成能力（未配置 `WIKIVELA_LLM_API_KEY`，当前仅验证检索预览模式）、macOS `PingFang SC` 与 Linux 环境的实机字体渲染。
- **联调观察**：在检索预览模式下，长文档中的 Markdown 表格/列表在摘要片段中被折叠成单行文本（由后端检索预览截断逻辑决定，属于 Codex 侧问答与正文格式化范畴，当前预览与引用溯源均正常可读无溢出）。

---

## 四、Neon 本轮改动文件清单（严守协作边界）

- `frontend/src/index.css`（新增共享 `--wv-*` 字体/字号/间距/色彩基元与 `@layer components`，完整保留并行更新的 `vela-*` 墨蓝强调色）
- `frontend/src/lib/workspaceVisuals.ts`
- `frontend/src/components/AppSidebar.tsx`
- `frontend/src/components/LibraryCard.tsx`
- `frontend/src/components/RecentDocumentsList.tsx`
- `frontend/src/components/LibrariesHome.tsx`
- `frontend/src/components/LibraryDetail.tsx`
- `frontend/src/App.tsx`
- `docs/reading/NEON_HANDOFF.md`（本报告）

未改动任何后端代码、`ChatWorkspace.tsx`、`AnswerRenderer.tsx`、`DocumentScope.tsx`、`ProvenanceDrawer.tsx`、`WorkspaceSearch.tsx`、`LoginPage.tsx`、`reading.css`、`types.ts`、`api.ts`、`README.md` 或 `package.json`；本轮未执行 `git commit` / `git push`。
