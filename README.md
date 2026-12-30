# WikiVela（维拉）

**WikiVela（中文名：维拉）** 是企业级智能知识库与业务助手平台（首版 `0.1.0`）：让员工拿到自己有权查看、在业务发生日有效、能直达原文核对的答案并附带材料清单；让知识维护者在制度变更、解析失败或成员撤权时可追踪、可重试、可阻断越权。

> 本仓库在 `E:\workspace\WikiVela` 独立开发，使用独立端口（后端 `8100` / 前端 `3100`）、独立配置与合成制度样本，不读取旧项目密钥，不迁移私人数据。WeKnora 仅提供产品灵感，全部交互、接口、数据模型与源码均为独立实现。

## 首版核心能力

- **服务端实时 RBAC 权限隔离**：空间成员权限（`reader` / `manager`）实时作用于选库、检索白名单、原文段落直达、会话重开与追问上下文。撤权后无陈旧缓存，依赖失权引用的历史回答整条隐藏。
- **业务生效日与索引就绪状态分离**：同一制度文号（如 `WV-FIN-REIMB`）支持多版本生效区间（`effective_from` ~ `effective_to`）；按申请日自动切换版本。解析失败的新版绝不标为已生效，也绝不退回已失效旧版冒充现行依据。
- **通用条款解析与零硬编码规则核验**：导入结构化 Markdown（`.md`）时自动按章节切分、记录原文 1-based 行号，并提取可由管理员复核/停用的数值阈值规则与材料清单；所有金额阈值、日期与清单条目均来自文档本身。
- **边界诚实**：缺申请日且跨版本结论相反时主动追问日期；无制度依据的补贴/事项如实说明缺失主题，不编造金额；未配置外部大模型 API 时明确标注为 **检索预览模式（模型生成未验证）**。
- **无重型依赖精简架构**：无 Redis、无 Chroma 原生进程、无 A2A 包装层、无聊天页后台运维轮询；SQLite WAL 单文件事务保障文档、分块、向量、规则与会话的一致性。

## 支持文档格式状态（首版）

| 格式 | 状态 | 说明 |
|---|---|---|
| Markdown (`.md`) | **已支持** | 支持 YAML Frontmatter 元数据、标题层级条款定位（精确行号）、表格保真切分与规则提取 |
| `.pdf` / `.docx` / `.pptx` / `.xlsx` / `.txt` | **暂未启用** | 首版聚焦可精确定位条款的 `.md`，上传其余格式会返回明确的 `UNSUPPORTED_FORMAT` 说明 |

## 干净环境五分钟启动

环境要求：Python `3.11+`（建议 `3.11`）与 Node.js `22+`。

### 1. 安装后端依赖并加载合成样本

```powershell
Set-Location E:\workspace\WikiVela
uv venv --python 3.11 .venv
uv pip install --python .\.venv\Scripts\python.exe -r requirements-dev.txt
Copy-Item .env.example .env
.\.venv\Scripts\python.exe scripts\seed_demo.py
```

如需直接初始化为「`v2.0` 解析失败」状态以演示 U1 故障保护与重试：

```powershell
.\.venv\Scripts\python.exe scripts\reset_demo_data.py --with-failed-v2
```

### 2. 启动后端服务（端口 `8100`）

```powershell
Set-Location E:\workspace\WikiVela
.\.venv\Scripts\python.exe run.py
```

- 健康检查：<http://127.0.0.1:8100/health>
- OpenAPI 文档：<http://127.0.0.1:8100/docs>

### 3. 启动前端工作台（端口 `3100`）

```powershell
Set-Location E:\workspace\WikiVela\frontend
npm install
npm run dev
```

打开浏览器访问：<http://127.0.0.1:3100>

## 演示账号与身份切换

点击页面右上角「切换身份」即可真实登出并切换以下任一账号（登录页也提供一键填入并调用真实 `/api/v1/auth/login`）：

| 账号 | 密码 | 角色与部门 | 默认授权空间 | 推荐体验路径 |
|---|---|---|---|---|
| `employee` | `Employee@WikiVela2026` | 普通员工（陈浩 · 研发部） | 仅 `kb-public`（公共制度库） | 查 6000 元报销（`2026-06-30` vs `2026-07-01`）→ 点 `[1]` 看原文 → 测 `7999` vs `8000` → 测缺日期追问与加班补贴拒答 |
| `finance` | `Finance@WikiVela2026` | 财务专员（林敏 · 财务部） | `kb-public` + `kb-finance`（财务专属库） | 查大额报销材料与抽检要点（可见 `FIN-AUDIT-MARK-902`）→ 被撤权后重开旧会话、直达引用与追问验证全链路失效 |
| `admin` | `Admin@WikiVela2026` | 系统管理员（周明 · 知识治理） | 全部空间治理权 | 建库、授权/一键撤权、上传 `.md`、查看解析失败原因、修复重试、规则复核与按需审计 |

## 运行自动化测试

```powershell
# 后端全量测试（覆盖 12 题验收、零硬编码采购制度、安全/去重/SSE/重置护栏）
Set-Location E:\workspace\WikiVela
.\.venv\Scripts\python.exe -m pytest --cov=backend --cov-report=term-missing

# 前端类型检查、组件与零轮询测试、生产构建
Set-Location E:\workspace\WikiVela\frontend
npm run typecheck
npm test
npm run build
```

## 安全重置演示数据

```powershell
Set-Location E:\workspace\WikiVela
.\.venv\Scripts\python.exe scripts\reset_demo_data.py
```

`reset_demo_data.py` 内置双层安全护栏：仅允许清理位于 `E:\workspace\WikiVela` 仓库内部且带有 `demo_marker.json`（`project == "WikiVela"`、`demo_data == true`）的演示数据目录，绝不会触碰原项目或外部目录。

## 可选接入真实大模型与神经向量模型

默认零模型配置下，系统以 `retrieval_preview`（确定性条款与结构化规则核验）+ `ngram_cosine` 词法混合检索运行，并在界面与接口中诚实标注「模型生成未验证」。如需开启真实大模型生成，在 `.env` 中填入：

```dotenv
WIKIVELA_LLM_API_KEY=your-api-key
WIKIVELA_LLM_BASE_URL=https://api.openai.com/v1
WIKIVELA_LLM_MODEL=your-model-name
```

如需启用本地神经向量模型，安装 `requirements-optional.txt` 并将 `WIKIVELA_EMBEDDING_BACKEND` 设为 `sentence_transformers`。

## 相关文档

- [12 题首轮验收规格](docs/ACCEPTANCE_SCENARIOS.md)
- [系统架构与精简设计](docs/ARCHITECTURE.md)
- [交付核验与 Codex 交接报告](docs/HANDOFF_REPORT.md)
