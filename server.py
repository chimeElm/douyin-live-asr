"""单直播间后台监控。独立于 Qt 和桌面端配置。"""
import argparse
import logging
import os
import signal
from pathlib import Path

from douyin_asr.monitor import Monitor
from douyin_asr.stream.fetcher import DouyinFetcher, DouyinFetchError, UnsupportedUrlError
from douyin_asr.utils import setup_logger

log = setup_logger()
logging.getLogger("httpx").setLevel(logging.WARNING)


def check(url):
    fetcher = DouyinFetcher()
    try:
        room = fetcher.fetch(url)
        log.info("%s | %s", room.anchor_name or url, "直播中" if room.is_live else "未开播")
        return 0
    except (DouyinFetchError, UnsupportedUrlError) as exc:
        log.error("无法确认开播状态: %s", exc)
        return 1
    finally:
        fetcher.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default=os.environ.get("ASR_URL"))
    parser.add_argument("--save-dir", type=Path, default=Path("recordings"))
    parser.add_argument("--interval", type=int, default=30, help="未开播轮询秒数，最低 15")
    parser.add_argument("--record-only", action="store_true", help="仅录音，跳过模型加载")
    parser.add_argument("--check", action="store_true", help="检测一次并退出")
    args = parser.parse_args()
    if not args.url:
        parser.error("请通过 --url 或 ASR_URL 指定直播间链接")
    if args.check:
        return check(args.url)

    failed = False

    def publish(event, *values):
        nonlocal failed
        if event == "error":
            failed = True
            log.error("%s", values[0])
        elif event == "log":
            level, message = values
            log.log({"WARN": 30, "ERROR": 40}.get(level, 20), "%s", message)
        elif event == "recording" and values[0]:
            log.info("正在录音 %s", values[1])
        elif event == "checking" and "模型" in values[0]:
            log.info("%s", values[0])

    monitor = Monitor({
        "live_url": args.url,
        "save_dir": str(args.save_dir.resolve()),
        "poll_interval": args.interval,
        "asr": not args.record_only,
        "background_asr": True,
    }, publish)

    def stop(signum, frame):
        monitor.request_stop()

    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)
    log.info("监控 %s | %s", args.url, "仅录音" if args.record_only else "录音和转写")
    monitor.run()
    log.info("监控已停止")
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
