"""通用工具：日志、文件名清洗。"""

import logging
from logging.handlers import RotatingFileHandler
import os
import re

LOGGER_NAME = "douyin_asr"
_LOG_DIR = os.path.join(os.path.expanduser("~"), ".douyin_live_asr", "logs")


def sanitize_filename(name: str, default: str = "live") -> str:
    """清洗文件名中的非法字符。"""
    if not name:
        return default
    cleaned = re.sub(r'[\\/:*?"<>|#]', "_", name)
    cleaned = re.sub(r"\s+", "", cleaned)
    cleaned = cleaned.strip("_")
    return (cleaned or default)[:60]


def setup_logger(name: str = LOGGER_NAME) -> logging.Logger:
    """获取全局 logger（控制台 + 文件，双端输出）。"""
    logger = logging.getLogger(name)
    if logger.handlers:
        return logger
    logger.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")

    console = logging.StreamHandler()
    console.setFormatter(fmt)
    logger.addHandler(console)

    try:
        os.makedirs(_LOG_DIR, exist_ok=True)
        fh = RotatingFileHandler(os.path.join(_LOG_DIR, "app.log"), maxBytes=5_000_000, backupCount=3, encoding="utf-8")
        fh.setFormatter(fmt)
        logger.addHandler(fh)
    except OSError:
        pass

    logger.propagate = False
    return logger
