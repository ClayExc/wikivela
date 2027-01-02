# WikiVela 部署、监控、备份与回退指引（v1.0-rc1）

> 所有容器与配置模板均不含任何凭据；保留原生 Python + npm 零依赖本机启动方式。

## 1. 本机原生启动（无需 Docker，默认 SQLite WAL）

```powershell
# 后端（使用独立数据目录示例）
$env:WIKIVELA_DATA_DIR = "E:\wikivela_prod_data"
.\.venv\Scripts\python.exe run.py

# 可选独立调度 Worker（处理周期数据源同步与定时只读助手任务）
.\.venv\Scripts\python.exe -m backend.jobs.worker --interval 5

# 前端开发 / 构建
cd frontend
npm ci
npm run build
```

## 2. 容器化启动（轻量单机 vs 企业双后端）

### 2.1 轻量单机栈（SQLite WAL + 本地文件存储）

```bash
cp deploy/.env.deploy.example deploy/.env.deploy
# 至少替换 WIKIVELA_SESSION_SECRET 为高强度随机串
docker compose -f deploy/docker-compose.yml up -d --build
# 如需启用后台定时调度 Worker
docker compose -f deploy/docker-compose.yml --profile worker up -d
```

### 2.2 企业扩展栈（PostgreSQL 16 + pgvector + MinIO + Worker）

```bash
cp deploy/.env.deploy.example deploy/.env.deploy
docker compose -f deploy/docker-compose.enterprise.yml up -d --build
```

> 说明：企业扩展栈在 `deploy/docker-compose.enterprise.yml` 中编排了 `pgvector/pgvector:pg16`、`minio/minio`、`backend`、`worker` 与 `frontend`，并配合 `backend/storage/pg_adapter.py` 与 AWS SigV4 对象存储适配器。上线前请在已启动 Docker 守护进程的目标环境执行完整容器联调。

健康探针与监控指标：
- 存活探针：`GET http://127.0.0.1:8100/health/live`
- 就绪探针：`GET http://127.0.0.1:8100/health/ready`（检查数据库、目录、任务与异步入库表，不触碰外部模型）
- Prometheus 指标：`GET http://127.0.0.1:8100/metrics`（生产建议配置 `WIKIVELA_METRICS_TOKEN`）
- Grafana 看板模板：`deploy/grafana-dashboard.json`（覆盖 QPS、P95 延迟、检索缓存命中率、模型错误率与任务状态）

## 3. 数据备份、校验与全新目录冷恢复

使用内置 SQLite 在线热备工具（`sqlite3.backup` + `uploads/` 原文件 + SHA-256 清单；支持 `blob://` 相对对象指针，跨目录恢复后原文件可字节级一致下载）：

```powershell
# 1) 热备
.\.venv\Scripts\python.exe deploy\backup_restore.py backup --data-dir .\data --out .\backups\snap-01

# 2) 校验文件 SHA-256 与 SQLite integrity_check（篡改任意字节将被拒绝）
.\.venv\Scripts\python.exe deploy\backup_restore.py verify --backup-dir .\backups\snap-01

# 3) 冷恢复至全新目录
.\.venv\Scripts\python.exe deploy\backup_restore.py restore --backup-dir .\backups\snap-01 --target-dir .\data_restored
```

## 4. 关闭新模块回退至核心工作流

如需停用业务助手或数据源/调度/渠道模块，只需设置环境变量后重启后端即可，原有文档、知识库、问答与 Wiki 完整不受影响：

```powershell
$env:WIKIVELA_ENABLE_AGENTS = "0"
$env:WIKIVELA_ENABLE_INTEGRATIONS = "0"
```
