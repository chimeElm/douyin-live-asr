"""Single-room recorder. Each reconnect creates an independent playable MP3."""
import json
import logging
import shutil
import signal
import subprocess
import threading
import time
from datetime import datetime

from imageio_ffmpeg import get_ffmpeg_exe

from douyin_asr.stream.fetcher import DouyinFetcher, DouyinFetchError
from .settings import ROOT, AUDIO, settings

room_url = ""
STOP = threading.Event()
FFMPEG = get_ffmpeg_exe()


def status(state, **data):
    path = ROOT / "status.json"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(dict(state=state, time=datetime.now().isoformat(timespec="seconds"),
                                   room=room_url, **data), ensure_ascii=False), encoding="utf8")
    tmp.replace(path)


def record(url, name, source, cfg):
    start = datetime.now()
    folder = AUDIO / start.strftime("%Y-%m-%d")
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / (cfg["room"] + start.strftime("_%Y%m%d_%H%M%S.mp3"))
    cmd = [FFMPEG, "-nostdin", "-loglevel", "error", "-n", "-rw_timeout", "12000000",
           "-i", url, "-map", "0:a:0", "-ac", "1", "-ar", "16000", "-c:a", "libmp3lame",
           "-b:a", f"{cfg['bitrate']}k", "-flush_packets", "1", "-write_xing", "0", str(path)]
    size = 0
    last = time.monotonic()
    status("connecting", anchor=name, file=str(path))
    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        while proc.poll() is None and not STOP.wait(1):
            current = path.stat().st_size if path.exists() else 0
            if current > size:
                if not size:
                    path.with_suffix(".meta.json").write_text(
                        json.dumps(dict(**cfg, anchor=name), ensure_ascii=False), encoding="utf8")
                    logging.info("开始录音 %s %s %s", name, source, path)
                size, last = current, time.monotonic()
                status("recording", anchor=name, file=str(path), source=source, bytes=size)
            elif time.monotonic() - last > 25:
                logging.warning("25 秒没有音频写入，重新获取流")
                break
            if shutil.disk_usage(ROOT).free < 2 * 1024**3:
                logging.error("磁盘剩余不足 2 GiB，保护系统并保留旧录音")
                break
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(6)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
        status("closed", file=str(path))
    logging.info("分片结束 %s 字节", size)
    return size


def main():
    global room_url
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    signal.signal(signal.SIGTERM, lambda *_: STOP.set())
    signal.signal(signal.SIGINT, lambda *_: STOP.set())
    AUDIO.mkdir(parents=True, exist_ok=True)
    fetcher = DouyinFetcher(timeout=10)
    wait = 15
    try:
        while not STOP.is_set():
            if shutil.disk_usage(ROOT).free < 2 * 1024**3:
                status("disk_low")
                logging.error("剩余空间不足 2 GiB，暂停录音")
                STOP.wait(300)
                continue
            cfg = settings()
            if not cfg["room"]:
                room_url = ""
                status("unconfigured")
                STOP.wait(5)
                continue
            room_url = "https://live.douyin.com/" + cfg["room"]
            status("checking")
            begin = time.monotonic()
            try:
                info = fetcher.fetch(room_url)
            except DouyinFetchError as exc:
                status("unknown", retry=wait)
                logging.warning("状态查询失败 %s，%ds 后重试", exc, wait)
                STOP.wait(wait)
                wait = min(60, wait * 2)
                continue
            wait = 15
            if not info.is_live:
                status("offline", anchor=info.anchor_name)
                STOP.wait(cfg["interval"])
                continue
            for source, url in (("audio", info.audio_url), ("flv", info.flv_url), ("hls", info.m3u8_url)):
                if not url or STOP.is_set():
                    continue
                if record(url, info.anchor_name, source, cfg) > 4096:
                    break
                logging.warning("%s 未能持续写入音频，尝试备用源", source)
                STOP.wait(1)
            STOP.wait(max(1, 15 - (time.monotonic() - begin)))
    finally:
        fetcher.close()
        status("stopped")


if __name__ == "__main__":
    main()
