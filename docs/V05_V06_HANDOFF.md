# WikiVela v0.5–v0.6 联合交付与实测报告（Neon）

> 对应计划：[docs/V05_V06_PLAN.md](./V05_V06_PLAN.md)  
> 覆盖范围：**v0.5（N51–N55）** 与 **v0.6（N61–N66）** 两个独立交付点  
> 仓库约束：**未执行 `git commit` 或 `git push`**，完整保留 Codex 在途的 v0.3/v0.4 改动（检索、Wiki、公共服务、`ChatWorkspace.tsx`、`README.md` 均零修改）；未读取任何用户密钥、未向任何外部企业群或第三方站点发消息、未修改正式数据目录 `E:\workspace\WikiVela\data` 或原项目 `E:\workspace\personal-kb-qa-system`。

---

## 1. 交付清单（按 N51–N66 划分）

### 1.1 v0.5 交付点｜业务助手、工具调用、多步执行、审批与 MCP（N51–N55）

| 任务 | 后端 / 前端 / 测试文件 | 主要接口与验证点 |
| :--- | :--- | :--- |
| **N51 助手目录与编辑** | `backend/agents/schema.py`<br>`backend/agents/runner.py`<br>`backend/api/agents.py`<br>`frontend/src/features/agents/api.ts`<br>`frontend/src/features/agents/AgentsPage.tsx` | `GET/POST /api/v1/agents`、`PATCH /api/v1/agents/{id}`、`POST /api/v1/agents/{id}/duplicate`、`POST /api/v1/agents/{id}/toggle`。支持个人与库内共享、名称/简介/指令/开场问题/知识库范围/工具白名单/步数与超时上限；只读成员可使用共享助手但不可改配置（403）或扩权；停用后新运行被拒（409）。 |
| **N52 工具与函数调用** | `backend/agents/tools.py`<br>`backend/agents/llm_adapter.py` | `GET /api/v1/agent-tools`。内置 4 个结构化工具：`kb_search`（只读检索）、`read_source`（只读原文）、`search_wiki`（仅已发布 Wiki）、`create_draft_note`（写操作，需审批）。严格参数校验、结果截断上限（6000 字）与超时，每次执行重验调用者实时权限与助手授权交集；文档内注入指令无法提权。非侵入式 `ToolCallingLLMAdapter` 复用既有模型配置调用原生 `tools`，模型不支持时返回明确提示。 |
| **N53 多步执行** | `backend/agents/runner.py` | `POST/GET /api/v1/agent-runs`、`POST /api/v1/agent-runs/{id}/cancel`、`POST /api/v1/agent-runs/{id}/retry`。受限多步循环（步数 1–8、超时 5–60s），到达上限进入 `stopped_limit` 并说明原因；无模型环境下诚实标注「检索核对模式（`no_model_grounded`）」并真实执行多步只读查证；只记录动作、来源、截断结果与耗时，不记录隐式推理。 |
| **N54 审批、上下文与记录** | `backend/agents/runner.py`<br>`backend/agents/tools.py` | `POST /api/v1/agent-runs/{id}/approvals/{aid}`、`GET/PUT/DELETE /api/v1/agent-preferences`。写工具先暂停为 `awaiting_approval` 展示目标与变更：拒绝审批不写数据，重复确认原子幂等只写一次，确认时二次核验管理权限；同 `idempotency_key` 幂等重连已有运行；撤权后历史工具输出/引用/会话摘要自动裁剪隐藏；重启后运行可查且不自动重放写请求；显式个人偏好支持保存/查看/删除，绝不自动记忆敏感文档或工具输出。 |
| **N55 MCP 客户端** | `backend/agents/mcp_client.py`<br>`backend/api/agents.py`<br>`frontend/src/features/agents/AgentsPage.tsx` | `GET/POST/PATCH/DELETE /api/v1/mcp-servers`、`POST /api/v1/mcp-servers/{id}/discover`、`POST /api/v1/mcp-servers/{id}/toggle`。仅管理员可配置（非管理员 403），支持 Streamable HTTP（JSON 与 SSE 响应）、工具发现与只读工具白名单、服务端环境变量凭据别名 `WIKIVELA_MCP_<ALIAS>_TOKEN`、默认关闭；畸形 JSON/断开/超时可恢复，禁止用户任意指定 URL 或执行本机命令。 |

### 1.2 v0.6 交付点｜数据源中心、持久队列、同步策略、渠道、观测与部署（N61–N66）

| 任务 | 后端 / 前端 / 部署文件 | 主要接口与验证点 |
| :--- | :--- | :--- |
| **N61 数据源中心** | `backend/integrations/schema.py`<br>`backend/integrations/sync_engine.py`<br>`backend/api/integrations.py`<br>`frontend/src/features/integrations/api.ts`<br>`frontend/src/features/integrations/IntegrationsPage.tsx` | `GET/POST/PATCH/DELETE /api/v1/sources`、`POST /api/v1/sources/{id}/test`、`POST /api/v1/sources/{id}/preview`、`POST /api/v1/sources/{id}/sync`、`GET /api/v1/sources/{id}/items`。直接复用 `backend/ingestion/connectors.py` 四个连接器（飞书知识库、飞书云盘、Confluence Cloud、GitLab）；凭据仅按环境变量别名解析；预读不入库；无权限用户看不到源端标题与配置（403/空列表）。 |
| **N62 任务队列与自动化** | `backend/jobs/schema.py`<br>`backend/jobs/queue.py`<br>`backend/jobs/worker.py`<br>`frontend/src/features/jobs/api.ts`<br>`frontend/src/features/jobs/JobsOpsPage.tsx` | `GET /api/v1/jobs`、`GET /api/v1/jobs/{id}`、`POST /api/v1/jobs/agent-scheduled`、`POST /api/v1/jobs/{id}/cancel`、`POST /api/v1/jobs/{id}/retry`，以及可选独立 worker `python -m backend.jobs.worker`。纯 SQLite WAL 持久队列，支持 `immediate`/`once`/`recurring`、`idempotency_key` 去重、同 `resource_key` 不并发、租约心跳与过期自动恢复、指数退避重试、所有者失权停止（`paused_revoked`）；定时助手任务强制锁定只读工具。 |
| **N63 同步策略** | `backend/integrations/sync_engine.py` | `POST /api/v1/sources/{id}/items/{item_id}/confirm-delete`。基于内容 SHA-256 摘要追踪 `created/updated/unchanged/skipped_local_edit/source_deleted/quarantined/failed`；来源不可达中止且不把全库判为已删；本地人工编辑版本（`source_origin='upload'`）受保护不覆盖；源删支持默认保留副本（`retain`）或隔离待管理员确认后删除（`quarantine`）；单调 `sync_generation` 防止旧任务覆写新结果。 |
| **N64 开放接口与渠道** | `backend/integrations/channels.py`<br>`backend/api/integrations.py`<br>`frontend/src/features/integrations/IntegrationsPage.tsx` | `GET/POST /api/v1/api-keys`、`POST /api/v1/api-keys/{id}/revoke`、`POST /api/v1/open/ask`、`GET/POST/DELETE /api/v1/channels`、`POST /api/v1/channels/{id}/{embed/ask,webhook/wecom,webhook/feishu}`。API Key 仅首次返回明文原值，存 SHA-256 哈希，支持作用域/过期/撤销/限流；网页嵌入与企微/飞书回调硬绑定助手与知识库，强制 HMAC-SHA256 验签、事件去重防重放与滑动窗口限流；匿名访客严禁下载原文件（`download_allowed: false`）。 |
| **N65 管理与观测** | `backend/api/integrations.py`<br>`backend/jobs/queue.py`<br>`frontend/src/features/jobs/JobsOpsPage.tsx` | `GET /api/v1/ops/overview`、`GET /api/v1/jobs/{id}`。按任务串联事件日志、错误脱敏（`[REDACTED]`）、失败重试与操作审计；无权限不可读（403）；无运行中任务页面零轮询；未知费用如实展示「未知（未配置服务商单价计费表）」。 |
| **N66 部署与恢复** | `deploy/Dockerfile.backend`<br>`deploy/Dockerfile.frontend`<br>`deploy/nginx.conf`<br>`deploy/docker-compose.yml`<br>`deploy/.env.deploy.example`<br>`deploy/backup_restore.py`<br>`deploy/DEPLOYMENT.md` | 前后端容器镜像、Compose 编排（含可选 `--profile worker` 独立调度服务）、`/health` 健康检查、命名数据卷、无凭据配置模板；内置 `sqlite3.backup` 热备 + `uploads` + SHA-256 清单与冷恢复脚本；已实测冷启动备份恢复与旧库副本幂等迁移。 |

### 1.3 共享公共文件的极小增量改动（已重读确认，零覆盖 Codex 改动）
- `backend/main.py`：仅追加导入与注册 `agents.router`、`integrations.router` 及幂等初始化函数（受环境变量 `WIKIVELA_ENABLE_AGENTS`、`WIKIVELA_ENABLE_INTEGRATIONS` 控制）。
- `frontend/src/lib/api.ts`：仅将 `requestJson` 加上 `export`（1 处单字改动）。
- `frontend/src/components/AppSidebar.tsx`、`frontend/src/App.tsx`：追加「业务助手」「数据源与渠道」「任务与观测」导航入口与懒加载路由。
- **公共接口需求（供 Codex 后续审阅）**：本轮无阻塞性公共接口变更需求；全部通过 `AppContainer` 既有服务与非侵入式适配器对接。

---

## 2. 启动方法、测试数量与实测证据

### 2.1 启动与复现命令
```powershell
# 1) 独立目录本机启动后端（清空外部密钥）
Set-Location E:\workspace\WikiVela
$env:WIKIVELA_DATA_DIR = "<任意隔离临时目录>"
.\.venv\Scripts\python.exe run.py

# 2) 可选独立调度 Worker
.\.venv\Scripts\python.exe -m backend.jobs.worker --interval 5

# 3) 启动前端开发服务
Set-Location E:\workspace\WikiVela\frontend
npm run dev

# 4) 备份、校验与冷恢复
.\.venv\Scripts\python.exe deploy\backup_restore.py backup --data-dir <数据目录> --out <备份目录>
.\.venv\Scripts\python.exe deploy\backup_restore.py verify --backup-dir <备份目录>
.\.venv\Scripts\python.exe deploy\backup_restore.py restore --backup-dir <备份目录> --target-dir <新目录>
```

### 2.2 自动化测试与构建结果
- **后端全量回归**：`.\.venv\Scripts\python.exe -m pytest -q` → **82 passed, 0 failed（96.36s）**
  - 其中新增 `tests/test_v05_agents.py`：**4 passed**（N51–N55：助手权限/停用/步数上限、未知工具与非法参数拦截、原生工具调用与不支持提示、审批拒绝不写与重复确认幂等、撤权隐藏历史上下文、重启查询不重放写请求、本地 Streamable HTTP MCP 发现/执行/畸形恢复）
  - 新增 `tests/test_v06_integrations.py`：**3 passed**（N61–N66：本地 GitLab 连接器测试/预读不入库/首次与增量同步/幂等去重/本地人工编辑保护/源删隔离确认/源不可达不误删/租约超时重启恢复/观测脱敏、作用域 API Key 仅首次明文/限流 429/撤销 401、企微与飞书 HMAC 验签+去重+网页匿名禁下载、热备 SHA-256 校验+冷恢复+旧库副本幂等迁移）
  - 既有全部测试（含 Codex 的 `test_v03.py`、`test_wiki.py`、`test_integrations.py` 等）：全部通过
- **前端检查、单测与生产构建**：
  - `npm run typecheck`（`tsc --noEmit`）：**0 错误**
  - `npm test`（Vitest）：**5 个测试文件 / 24 项全部通过**（含新增 `frontend/src/test/v05_v06.test.tsx` 2 项）
  - `npm run build`（`tsc -b && vite build`）：**构建成功且零告警（4.46s）**，`AgentsPage`（31.42 kB）、`IntegrationsPage`（22.43 kB）、`JobsOpsPage`（12.91 kB）、`WikiWorkspace`（58.36 kB）均独立懒加载拆包
- **Docker Compose 语法校验**：`docker compose -f deploy/docker-compose.yml config --quiet` → **退出码 0（通过）**

### 2.3 真实浏览器全链路实测（独立数据 `scratch/v05_v06_e2e_data`，无密钥）
- **v0.5 桌面端 1366×820 — 业务助手创建、4 步工具链执行、写草稿审批确认与原文溯源**：  
  `C:/Users/Administrator/.gemini/antigravity/brain/1ab5461d-3aea-4294-911c-2ceadf617f86/browser_evidence/bc6f929f-3b59-46be-9fbd-047ceeca63c4/final_step_22.png`
  - 实测创建库内共享助手 `设备运维排障助手` -> 运行 `E-42 定影组件过温告警怎么处理` + 提案草稿 `E-42 助手审批草稿` -> 展示 4 个工具步骤（`kb_search`/`read_source`/`search_wiki`/`create_draft_note`）并暂停在 `待审批确认` -> 点击 `确认写入草稿` 幂等落库 Wiki 草稿并点击 `[1]` 弹出 `ProvenanceDrawer` -> 验证 `个人偏好` 保存与 `MCP 外接工具` 管理页；全程 50 个网络请求零非 2xx、0 控制台错误。
- **v0.6 桌面端 1366×820 — 数据源、API Key、企业渠道、任务观测、只读成员隔离与移动端 `390x844`**：  
  `C:/Users/Administrator/.gemini/antigravity/brain/1ab5461d-3aea-4294-911c-2ceadf617f86/browser_evidence/bc6f929f-3b59-46be-9fbd-047ceeca63c4/final_step_53.png`
  - 实测创建 GitLab 数据源并无密钥「连接测试」诚实报错、创建作用域 API Key（原值仅首次显示、列表脱敏 `wv_...***`）、创建网页嵌入渠道绑定、调度一次只读助手任务并展示 `[enqueue]/[start]/[agent_run]/[done]` 事件时间线与「累计模型费用：未知」；切至普通只读成员 `member_zhou` 验证侧栏无「数据源与渠道 / 任务与观测 / 模型设置」且共享助手不可编辑/不可见 MCP；移动端 `390x844` 验证「任务与观测」与「业务助手」`html`/`body` 宽度严格 `390px` 零横向溢出。

---

## 3. 外部平台联调状态与未验证项（如实单列）

| 外部依赖 / 场景 | 本地模拟 / 沙箱实测状态 | 真实外部联调状态 |
| :--- | :--- | :--- |
| **GitLab 连接器** | 已通过本地 HTTP 模拟仓完成连接测试、预读、首次/增量同步、人工编辑保护、隔离删除与源不可达恢复（`test_v06_integrations.py`） | 未联调真实 GitLab 租户（无用户凭据） |
| **飞书知识库 / 飞书云盘 / Confluence Cloud 连接器** | 已复用既有 `backend/ingestion/connectors.py`（既有 `tests/test_integrations.py` 22 项单测全部通过）并在数据源中心完成配置与无密钥报错实测 | 未联调真实飞书/Confluence 租户（无用户凭据） |
| **企业微信机器人 / 飞书机器人回调** | 已通过本地 HMAC-SHA256 签名回调与事件去重完成沙箱实测（`test_v06_integrations.py`） | 未向真实企业群或外部租户发送消息（未授权） |
| **Streamable HTTP MCP 客户端** | 已通过本地回环 MCP 服务端完成工具发现、白名单只读执行与畸形响应恢复（`test_v05_agents.py`） | 未联调第三方远程 MCP 生产服务 |
| **真实 LLM 原生 Tool Calling 与模型费用** | 已通过自定义适配器单测验证多步原生工具调用与服务商不支持提示（`test_v05_agents.py`），无模型环境诚实运行检索核对模式 | 未联调真实外部付费模型 API（无密钥），未知费用界面如实展示「未知」 |
| **Docker 容器镜像构建与容器运行** | 已完成 Dockerfile/Nginx/Compose 编写与 `docker compose config` 校验通过，且本机 Python 完整验证冷启动、热备 SHA-256 校验、冷恢复与旧库副本迁移 | 未在本机拉取基础镜像执行 `docker compose up --build` |

---

## 4. 体验与闭环打磨（本轮追加完成）

在完成 N51–N66 基础交付后，顺手补齐了以下 4 项高价值打磨并通过回归测试：

1. **业务助手 SSE 实时步骤推送与持久化取消**：新增 `POST /api/v1/agent-runs/stream` 实时推送 `start / step / done` 事件；取消状态同步校验 SQLite `agent_runs.status`，避免多进程/worker 内存不一致；前端 `AgentsPage` 展示实时步骤进度与「取消运行」按钮。
2. **助手连续会话、文档级范围限定与步骤展开**：`AgentsPage` 支持同一助手的连续会话上下文与「新建会话」按钮；编辑器在勾选知识库后支持按需勾选具体就绪文档（`document_ids`）；步骤时间线支持一键「展开 / 收起」查看完整工具输出。
3. **数据源周期与 SQLite 队列自动联动 + 按需刷新**：创建/更新/暂停/删除数据源时自动在 `jobs` 表维护或取消对应的 `recurring` 周期任务（`sync_source_recurring_schedule`）；前端数据源表单支持选择周期频率；`JobsOpsPage` 仅在 `has_active_jobs === true` 时开启 5 秒自动刷新，无任务时严格零轮询。
4. **开放 API Key 与网页嵌入本地沙箱试测**：`IntegrationsPage` 为新建 API Key 与匿名只读网页嵌入渠道增加本机试跑面板（仅请求本机 `/api/v1/open/ask` 与 `/api/v1/channels/{id}/embed/ask`，绝不发外网），直观核验作用域与 `匿名禁下载`。

---

## 5. 如何关闭新功能回到原有 v0.4 工作流

设置以下环境变量并重启后端，即可零破坏关闭 v0.5 业务助手与 v0.6 数据源/调度/渠道模块，原有文档管理、混合检索、流式问答、模型设置与团队 Wiki 完整保留可用：

```powershell
$env:WIKIVELA_ENABLE_AGENTS = "0"
$env:WIKIVELA_ENABLE_INTEGRATIONS = "0"
```
