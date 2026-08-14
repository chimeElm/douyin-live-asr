"""配置读写：持久化到用户主目录 ~/.douyin_live_asr/config.json。"""

import json
import os

CONFIG_DIR = os.path.join(os.path.expanduser("~"), ".douyin_live_asr")
CONFIG_FILE = os.path.join(CONFIG_DIR, "config.json")

# 项目根目录（douyin-live-asr/）
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

DEFAULT_CONFIG: dict = {
    "live_url": "",
    "cookies": "",
    "save_dir": os.path.join(PROJECT_ROOT, "recordings"),
    "prefer_hls": False,
    "record_mp3": True,      # 是否保存 MP3 录音（仅转写时为 False）
    "use_punct": True,       # 是否启用标点恢复（ct-punc-c 模型）
    "pause_detection": True,  # 是否检测停顿并插入 [停顿xx秒] 标记
    "pause_threshold": 2.0,   # 停顿阈值（秒，最小 1.0）
    "show_timestamp": True,   # 输出/字幕中是否带 [HH:MM:SS] 时间线
    "poll_interval": 60,
    "model_device": "cpu",
    "asr_chunk_ms": 600,
}


def load_config() -> dict:
    """读取配置，缺失项用默认值补齐。"""
    cfg: dict = {}
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            cfg = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        pass
    return {**DEFAULT_CONFIG, **cfg}


def save_config(cfg: dict) -> None:
    """保存配置。"""
    os.makedirs(CONFIG_DIR, exist_ok=True)
    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
