"""Loguru 日志配置。"""

import sys
from pathlib import Path

from loguru import logger


def setup_logger(log_level: str = "INFO"):
    """配置控制台与按天轮转的文件日志。

    默认 ``trace_id`` 让启动阶段日志也能使用统一格式；请求处理中由中间件通过
    ``logger.contextualize`` 覆盖它。
    """

    logger.remove()
    logger.configure(extra={"trace_id": "--------"})
    log_format = (
        "<green>{time:YYYY-MM-DD HH:mm:ss.SSS}</green> | "
        "<level>{level: <8}</level> | "
        "<cyan>{extra[trace_id]}</cyan> | "
        "<cyan>{name}:{function}:{line}</cyan> - <level>{message}</level>"
    )

    logger.add(
        sys.stdout,
        level=log_level.upper(),
        format=log_format,
        enqueue=True,
    )

    log_dir = Path("./logs")
    log_dir.mkdir(exist_ok=True)
    logger.add(
        log_dir / "app_{time:YYYY-MM-DD}.log",
        level="DEBUG",
        format=log_format,
        rotation="00:00",
        retention="7 days",
        compression="zip",
        enqueue=True,
    )

    return logger
