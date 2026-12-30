"""WikiVela 单命令本地启动入口（默认监听 127.0.0.1:8100）。"""

from __future__ import annotations

import uvicorn

from backend.core.config import Settings


def main() -> None:
    cfg = Settings()
    uvicorn.run(
        "backend.main:app",
        host=cfg.host,
        port=cfg.port,
        reload=False,
    )


if __name__ == "__main__":
    main()
