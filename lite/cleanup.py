"""Expire only dated MP3 recordings, preserving transcripts and summaries."""
import calendar
from datetime import datetime

from .settings import ROOT, AUDIO, read_json, valid


def expires(stamp):
    year = stamp.year + (stamp.month == 12)
    month = stamp.month % 12 + 1
    day = min(stamp.day, calendar.monthrange(year, month)[1])
    return stamp.replace(year=year, month=month, day=day)


def cleanup(now):
    status = read_json(ROOT / "status.json", {})
    if AUDIO.is_symlink():
        raise RuntimeError("录音根目录不能为符号链接")
    for path in AUDIO.glob("*/*.mp3"):
        if not valid(path) or (status.get("file") == str(path)
                               and status.get("state") in ("connecting", "recording")):
            continue
        if expires(datetime.fromtimestamp(path.stat().st_mtime)) < now:
            path.unlink()
            print("录音已过保留期", path)


if __name__ == "__main__":
    cleanup(datetime.now())
