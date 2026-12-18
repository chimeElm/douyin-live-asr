"""Persistent scoring configuration, session discovery, and job storage."""
import hashlib
import json
import os
import re
import tempfile
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

from .settings import AUDIO, ROOT, STEM, folder, read_json, settings

STORE = Path(os.environ.get("ASR_SCORE_DIR", "/var/lib/liveasr-web/scoring"))
CONFIG = STORE / "settings.json"
REQUESTS = STORE / "requests"
JOBS = STORE / "jobs"
STOPS = STORE / "stops"
ACTIVE = ("queued", "running", "waiting")
DEFAULT = dict(enabled=False, url="", model="", effort="high", timeout=900,
               max_tokens=65536, prompt="", template="")
WINDOW = 3600
SCORE_DELAY = 60


def save_json(path, data):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf8", dir=path.parent, delete=False) as f:
        try:
            json.dump(data, f, ensure_ascii=False, allow_nan=False)
            f.close()
            os.replace(f.name, path)
        finally:
            Path(f.name).unlink(missing_ok=True)


def config():
    saved = read_json(CONFIG, {}) or {}
    loaded = {**DEFAULT, **{k: v for k, v in saved.items() if k in DEFAULT or k == "api_key"}}
    if "max_tokens" not in saved and official_deepseek(loaded["url"]):
        loaded["max_tokens"] = 300000
    return loaded


def official_deepseek(url):
    return urlsplit(url).hostname == "api.deepseek.com"


def configure(data):
    old = config()
    candidate = {k: data[k] for k in DEFAULT}
    candidate["url"] = candidate["url"].rstrip("/")
    if not candidate["url"].endswith("/chat/completions"):
        candidate["url"] += "/chat/completions"
    url = urlsplit(candidate["url"])
    if (url.scheme != "https" or not url.hostname or url.username or url.password
            or url.query or url.fragment):
        raise ValueError("请填写 HTTPS 的 OpenAI 兼容地址")
    if not isinstance(candidate["enabled"], bool):
        raise ValueError("自动评分设置有误")
    for key, limit in (("model", 150), ("prompt", 28000), ("template", 3000)):
        if not isinstance(candidate[key], str) or not candidate[key].strip() or len(candidate[key]) > limit:
            raise ValueError("模型、技能提示词和短评模板不能为空，且应在字段长度范围内")
    if any("{"+field+"}" not in candidate["template"] for field in ("duration","total","professional","richness","continuity","losses","advice")):
        raise ValueError("微信模板需保留时长、总分、各维度及失分和改进占位符")
    if candidate["effort"] not in ("low", "medium", "high", "xhigh", "max"):
        raise ValueError("请选择深度思考等级")
    for key, lo, hi in (("timeout", 120, 1800), ("max_tokens", 2048, 300000)):
        if type(candidate[key]) is not int or not lo <= candidate[key] <= hi:
            raise ValueError("超时或输出 token 上限超出范围")
    secret = data.get("api_key", "").strip()
    if len(secret) > 512 or not secret.isascii() or any(c.isspace() for c in secret):
        raise ValueError("API Key 格式有误")
    candidate["api_key"] = secret or (old.get("api_key", "") if old["url"] == candidate["url"] else "")
    if not candidate["api_key"]:
        raise ValueError("请填写该 API 地址的密钥")
    save_json(CONFIG, candidate)


def fingerprint(cfg):
    fields = ("url", "model", "effort", "max_tokens", "prompt", "template")
    return hashlib.sha256(json.dumps([cfg[k] for k in fields], ensure_ascii=False).encode()).hexdigest()[:16]


def start_time(stem):
    return datetime.strptime(stem.split("_", 1)[1], "%Y%m%d_%H%M%S").timestamp()


def record_file(stem, suffix):
    return folder(stem) / (stem + "." + suffix)


def catalog(now=None):
    now = time.time() if now is None else now
    status = read_json(ROOT / "status.json", {})
    room = status.get("room", "").rsplit("/", 1)[-1]
    active = Path(status.get("file", "")).stem if status.get("state") in ("recording", "connecting") else ""
    grouped = {}
    automatic_room = settings()["room"]
    for directory in AUDIO.glob("*"):
        if not directory.is_dir() or directory.is_symlink():
            continue
        stems = {path.name.split(".", 1)[0] for path in directory.iterdir()
                 if not path.is_symlink() and path.name.endswith((".mp3", ".summary.json", ".jsonl", ".txt"))}
        for stem in stems:
            if not STEM.fullmatch(stem) or folder(stem) != directory:
                continue
            try:
                start = start_time(stem)
            except ValueError:
                continue
            summary = read_json(record_file(stem, "summary.json"), {}) or {}
            duration = summary.get("seconds", 0)
            audio = record_file(stem, "mp3")
            end = start + duration
            if not duration:
                try:
                    if audio.stat().st_size < 1024 and active != stem:
                        continue
                    end = max(end, audio.stat().st_mtime)
                except FileNotFoundError:
                    continue
            ready = bool(duration and record_file(stem, "jsonl").is_file())
            grouped.setdefault(stem.split("_")[0], []).append((start, stem, end, duration, ready))
    result = {}
    for number, fragments in grouped.items():
        current = None
        for start, stem, end, duration, ready in sorted(fragments):
            if current is None or start - current["end"] > WINDOW:
                current = dict(id=stem, room=number, start=start, end=end,
                               seconds=0, members=[], ready=True, live=False)
                result[stem] = current
            current["end"] = max(end, current["end"])
            current["seconds"] += duration
            current["members"].append(stem)
            current["ready"] &= ready
            current["live"] |= stem == active
        offline = room == number and status.get("state") == "offline"
        seen = read_json(STORE / "offline.json", {})
        confirmed = offline and seen.get("room") == number and seen.get("count", 0) >= 2
        for session in (s for s in result.values() if s["room"] == number):
            earlier = session is not current
            observed = seen.get("since", 0) if confirmed and not earlier else 0
            session["due"] = max(session["end"], observed) + SCORE_DELAY
            session["closed"] = (not session["live"] and now >= session["due"]
                                 and (confirmed or earlier or now > session["end"] + WINDOW))
            session["preview"] = not session["live"] and (offline or earlier)
            session["automatic"] = (number == automatic_room and session["closed"]
                                    and (earlier or confirmed))
    return result


def input_digest(members):
    digest = hashlib.sha256()
    for stem in members:
        digest.update(stem.encode())
        for ext in ("summary.json", "jsonl"):
            with record_file(stem, ext).open("rb") as f:
                for chunk in iter(lambda: f.read(65536), b""):
                    digest.update(chunk)
    return digest.hexdigest()


def versions(session_id):
    if not STEM.fullmatch(session_id):
        return []
    return sorted(filter(None, (read_json(p) for p in JOBS.glob(session_id + ".*.json"))),
                  key=lambda j: j["created"], reverse=True)


def stopped_at(session_id):
    return (read_json(STOPS / (session_id + ".json"), {}) or {}).get("created", 0)


def job_stopped(job):
    return job["state"] in ACTIVE and job["created"] <= stopped_at(job["id"])


def discard(stem):
    for directory in (JOBS, REQUESTS, STOPS, STORE / "delivery"):
        for path in directory.glob("*.json"):
            item = read_json(path, {}) or {}
            if stem in item.get("members", []):
                path.unlink(missing_ok=True)


def parse_time(ts):
    return datetime.fromtimestamp(ts).strftime("%m月%d日 %H:%M")
