"""Shared configuration and recording filename rules."""
import json
import os
import re
from pathlib import Path

ROOT = Path(os.environ.get("ASR_DATA", "/var/lib/liveasr"))
AUDIO = ROOT / "recordings"
CONFIG = Path(os.environ.get("ASR_CONFIG", "/var/lib/liveasr-web/settings.json"))
DEFAULT = dict(room="", interval=20, pause=2.0, bitrate=32)
STEM = re.compile(r"[0-9]{1,20}_[0-9]{8}_[0-9]{6}")


def validate(data):
    if not isinstance(data, dict) or set(data) != set(DEFAULT):
        raise ValueError
    if not isinstance(data["room"], str) or not re.fullmatch(r"[0-9]{1,20}", data["room"]):
        raise ValueError
    if type(data["interval"]) is not int or not 15 <= data["interval"] <= 600:
        raise ValueError
    if type(data["pause"]) not in (int, float) or not 1 <= data["pause"] <= 60:
        raise ValueError
    if type(data["bitrate"]) is not int or data["bitrate"] not in (24, 32, 48, 64):
        raise ValueError
    return data


def read_json(path, fallback=None):
    try:
        return json.loads(path.read_text(encoding="utf8"))
    except (OSError, ValueError):
        return fallback


def settings():
    try:
        return validate(read_json(CONFIG))
    except ValueError:
        return DEFAULT.copy()


def folder(stem):
    _, date, _ = stem.split("_")
    return AUDIO / f"{date[:4]}-{date[4:6]}-{date[6:]}"


def valid(path):
    return (STEM.fullmatch(path.stem) and path.parent == folder(path.stem)
            and not path.parent.is_symlink() and not path.is_symlink() and path.is_file())
