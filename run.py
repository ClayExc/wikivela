"""本地开发启动入口：``python run.py``。"""

import sys
from pathlib import Path

# 项目当前采用 backend 作为 Python import root。
sys.path.insert(0, str(Path(__file__).resolve().parent / "backend"))

import uvicorn

from core.config import settings


if __name__ == "__main__":
    print("=" * 50)
    # Windows 服务、重定向输出或 GBK 终端不一定能编码 Emoji；启动入口只输出
    # 可在常见中文控制台稳定显示的文本，避免日志装饰字符阻断整个服务启动。
    print("个人知识库智能问答系统启动中...")
    print(f"接口文档: http://localhost:{settings.server_port}/docs")
    print("=" * 50)

    uvicorn.run(
        "main:app",
        host=settings.server_host,
        port=settings.server_port,
        reload=True,
        reload_dirs=["backend"],
    )
