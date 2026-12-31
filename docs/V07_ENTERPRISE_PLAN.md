# WikiVela v0.7 ｜ 企业生产级承重柱攻坚计划

> 目标：直面“原型/开发玩具”与“真实企业生产上线”之间的 5 道工程鸿沟，不堆砌花哨壳子，把真正决定企业能否上线的 5 根承重柱逐一夯实并给出可复现的压测与验收证据。

## 五大承重柱与交付范围

| 承重柱 | 要解决的真实企业痛点 | 本轮实做方案 | 验收标准 |
| :--- | :--- | :--- | :--- |
| **柱 1：工业级文档解析与异步入库** | 真实企业文档含大量 `.xlsx` / `.pptx` / `.csv` / `.html` 与扫描 PDF；HTTP 同步上传大文件易阻塞超时 | 1. 接入真实 `.xlsx`（多工作表+Markdown 表格行范围）、`.pptx`（逐页幻灯片+表格+备注）、`.csv`（编码探测+表格）、`.html` 解析器；<br>2. 接入可插拔外部 OCR/版面服务适配器（`WIKIVELA_OCR_ENDPOINT`），扫描 PDF/图片可转交 OCR 并在未配时明确指引；<br>3. 增加异步批量入库接口（`POST /api/v1/enterprise/ingestion/async-upload`），通过 SQLite 持久队列异步解析与索引，不阻塞 HTTP 请求 | 真实 `.xlsx` / `.pptx` / `.csv` / `.html` 与模拟 OCR 扫描 PDF 全部成功入库、检索、带精确位置（工作表行号/幻灯片页码）溯源；异步入库即时返回 202 并由队列完成 |
| **柱 2：真实企业协议（企微 & 飞书）与连接器抗压** | 先前的 `/webhook/wecom` 与 `/webhook/feishu` 仅是自创 JSON+HMAC 沙箱，无法通过企业微信与飞书官方后台验证 | 1. 企业微信真实 `WXBizMsgCrypt` 协议：`GET` 校验 `msg_signature` + AES-256-CBC 解密 `echostr`；`POST` 解密 `<xml><Encrypt>...</Encrypt></xml>`、去重、调用绑定只读助手并返回加密 XML 响应；<br>2. 飞书事件订阅 2.0 真实协议：支持明文与 `SHA256(encrypt_key)` AES-256-CBC 加密的 `url_verification` `challenge` 握手与 `im.message.receive_v1` 消息解析；<br>3. 连接器 429 `Retry-After` / 5xx 指数退避重试封装 | 用真实企微 AES-256-CBC XML 加密报文与真实飞书 AES-256-CBC 加密事件报文全链路加解密验通（不向真实外部租户发消息）；模拟 429/503 连接器自动退避重试成功 |
| **柱 3：企业身份 SSO（OIDC）、部门动态 RBAC 与持久化安全控制** | 无 SSO 无法通过企业 IT 审核；手工管账号无法应对转岗/离职；内存限流重启清零；审计缺防篡改 | 1. 标准 OIDC/OAuth2 SSO（PKCE S256 + SQLite `state/nonce` 防重放 + JIT 建号与部门同步 + 离职停用自动吊销会话）；<br>2. 部门-知识库自动权限映射（`department_kb_bindings`）与组织架构批量同步（转岗自动撤销旧部门库权限、离职即刻踢出全会话）；<br>3. 限流桶从进程内存迁入 SQLite 原子滑动窗口表（`rate_limit_buckets`），跨重启/多 worker 生效；<br>4. 防篡改 SHA-256 哈希链审计表（`enterprise_audit_chain`）与一键验链接口（任意篡改/删行立即可检） | 本地模拟 OIDC IdP 走通完整授权码+PKCE 登录；员工转岗/离职同步后秒级失去旧库访问与会话；SQLite 限流重启后依然生效；篡改审计表任意字节被 `verify` 立即检出 |
| **柱 4：版本化数据库迁移框架与万级分块压测** | `CREATE TABLE IF NOT EXISTS` 无法支撑线上平滑演进；缺少万级分块并发读写实测与诚实容量边界 | 1. 建立带版本号与校验和的 `schema_migrations` 迁移引擎（支持幂等升级、防篡改校验、旧库副本升级验证）；<br>2. 编写 `scripts/benchmark_scale.py`，在隔离目录注入 500 篇多格式文档 / 10,000+ 分块，实测入库吞吐、20 并发混合检索 P50/P95/P99、并发写锁冲突与峰值内存，输出诚实报告 `docs/v07/SCALE_BENCHMARK.md` | 迁移引擎在旧库副本上幂等跑通并记录版本清单；压测脚本输出真实指标并明确标出 SQLite 单机容量天花板与切 Postgres/pgvector 触发阈值 |
| **柱 5：企业治理控制台 UI + 登录页 SSO 入口 + 全量实测** | 管理员需要可视化管理 SSO、部门映射、异步入库、企微/飞书协议自检与防篡改审计链 | 新增管理员专属「企业治理」工作台（`frontend/src/features/enterprise/`）与登录页按需展示的 OIDC SSO 登录按钮（未配置时保持原样零干扰）；全量后端/前端单测与真实浏览器桌面/移动端实测 | 桌面 1366×820 与移动端 390×844 零溢出零报错；完整记录实测数据、截图与仍需外部基础设施配合的客观缺口 |

## 协作与安全边界
- 保留 Codex 在途全部 v0.3/v0.4 改动，不覆盖 `backend/qa/*`、`backend/retrieval/*`、`backend/services/wiki*`、`backend/api/wiki.py`、`ChatWorkspace.tsx`、`README.md`。
- 不提交、不推送、不读用户密钥、不向外部租户发送真实消息、不改动正式数据目录 `E:\workspace\WikiVela\data`。
