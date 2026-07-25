"""本地开发启动入口：``python run.py``。"""

import os
import sys

# 必须在导入模型相关模块前设置；部署环境可通过环境变量覆盖。
os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")

# 项目当前采用 backend 作为 Python import root。
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "backend"))

import uvicorn

from core.config import settings


if __name__ == "__main__":
    print("=" * 50)
    print("🚀 个人知识库智能问答系统启动中...")
    print(f"📖 接口文档: http://localhost:{settings.server_port}/docs")
    print("=" * 50)

    uvicorn.run(
        "main:app",
        host=settings.server_host,
        port=settings.server_port,
        reload=True,
        reload_dirs=["backend"],
    )
