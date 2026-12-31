# WikiVela 部署、升级、备份与回退指引（N66）

> 所有容器与配置模板均不含任何凭据；保留原生 Python + npm 本机启动方式。

## 1. 本机原生启动（无需 Docker）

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

## 2. 容器化启动（Docker Compose）

```bash
cp deploy/.env.deploy.example deploy/.env.deploy
# 仅启动前后端核心服务
docker compose -f deploy/docker-compose.yml up -d --build
# 如需启用后台定时调度 Worker
docker compose -f deploy/docker-compose.yml --profile worker up -d
```

健康检查：`GET http://127.0.0.1:8100/health`。

## 3. 数据备份、校验与冷恢复

使用内置 SQLite 在线热备工具（`sqlite3.backup` + `uploads/` 原文件 + SHA-256 清单）：

```powershell
# 1) 热备
.\.venv\Scripts\python.exe deploy\backup_restore.py backup --data-dir .\data --out .\backups\snap-01

# 2) 校验文件 SHA-256 与 SQLite integrity_check
.\.venv\Scripts\python.exe deploy\backup_restore.py verify --backup-dir .\backups\snap-01

# 3) 冷恢复至新目录
.\.venv\Scripts\python.exe deploy\backup_restore.py restore --backup-dir .\backups\snap-01 --target-dir .\data_restored
```

## 4. 关闭新模块回到原有工作流

如需停用 v0.5 助手或 v0.6 数据源/调度/渠道模块，只需设置环境变量后重启后端即可，原有文档、知识库、问答与 Wiki 完整不受影响：

```powershell
$env:WIKIVELA_ENABLE_AGENTS = "0"
$env:WIKIVELA_ENABLE_INTEGRATIONS = "0"
```
