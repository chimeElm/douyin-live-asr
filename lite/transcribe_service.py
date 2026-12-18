"""Follow the local MP3 independently. Reprocess unfinished files on restart."""
import json
import logging
import os
import subprocess
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import sherpa_onnx as sherpa
from imageio_ffmpeg import get_ffmpeg_exe

from .settings import ROOT, valid, read_json
MODELS = Path(os.environ.get("ASR_MODELS", "/opt/liveasr/models"))
RATE = 16000
HEARTBEAT = ROOT / "asr.heartbeat"



def recording(path):
    state = ROOT / "status.json"
    try:
        data = json.loads(state.read_text(encoding="utf8"))
        return (data.get("file") == str(path) and data["state"] in ("connecting", "recording")
                and time.time() - state.stat().st_mtime < 45)
    except (OSError, ValueError):
        return False


def samples(path):
    # Decode from disk so inference can trail the live stream without losing audio.
    cmd = [get_ffmpeg_exe(), "-v", "error", "-probesize", "4096", "-analyzeduration", "0",
           "-f", "mp3", "-i", "pipe:0", "-ar", str(RATE), "-ac", "1", "-f", "s16le", "pipe:1"]
    with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as decoder:
        def feed():
            with path.open("rb") as src, decoder.stdin as dest:
                while decoder.poll() is None:
                    data = src.read(32768)
                    if data:
                        dest.write(data)
                        dest.flush()
                    elif recording(path):
                        time.sleep(0.5)
                    else:
                        dest.write(src.read())
                        return

        thread = threading.Thread(target=feed, daemon=True)
        thread.start()
        try:
            while raw := decoder.stdout.read(1024):
                yield np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768
            thread.join(timeout=2)
            if decoder.wait(timeout=5):
                raise ValueError("MP3 无法正常解码")
        finally:
            if decoder.poll() is None:
                decoder.kill()


def transcribe(path, recognizer, config):
    start = datetime.strptime(path.stem.split("_", 1)[1], "%Y%m%d_%H%M%S")
    vad = sherpa.VoiceActivityDetector(config, buffer_size_in_seconds=60)
    threshold = read_json(path.with_suffix(".meta.json"), {}).get("pause", 2.0)
    count = 0
    previous = 0
    pauses = []
    logging.info("开始处理 %s", path)
    with path.with_suffix(".txt").open("w", encoding="utf8", buffering=1) as text, \
            path.with_suffix(".jsonl").open("w", encoding="utf8", buffering=1) as events:
        def emit(kind, left, right, content):
            stamp = start + timedelta(seconds=left)
            print(f"[{stamp:%H:%M:%S}] {content}", file=text)
            event = dict(type=kind, time=stamp.isoformat(timespec="milliseconds"),
                         start=round(left, 3), end=round(right, 3),
                         duration=round(right-left, 3), text=content)
            print(json.dumps(event, ensure_ascii=False), file=events)

        def gap(end):
            if end - previous >= threshold:
                pauses.append(end - previous)
                emit("pause", previous, end, f"（停顿{end-previous:.2f}秒）")

        def drain():
            nonlocal previous
            while not vad.empty():
                segment = vad.front
                left = max(previous, segment.start / RATE)
                right = min(count / RATE, (segment.start + len(segment.samples)) / RATE)
                gap(left)
                stream = recognizer.create_stream()
                stream.accept_waveform(RATE, segment.samples)
                recognizer.decode_stream(stream)
                content = stream.result.text.strip()
                emit("speech", left, right, content or "（未识别出文字）")
                previous = right
                vad.pop()

        tick = time.monotonic()
        for block in samples(path):
            count += len(block)
            if time.monotonic() - tick >= 5:
                HEARTBEAT.touch()
                tick = time.monotonic()
            vad.accept_waveform(block)
            drain()
        vad.flush()
        drain()
        gap(count / RATE)

    summary = dict(bytes=path.stat().st_size, seconds=round(count/RATE, 3),
                   pauses=len(pauses), pause_seconds=round(sum(pauses), 3),
                   longest_pause=round(max(pauses, default=0), 3))
    tmp = path.with_suffix(".summary.tmp")
    tmp.write_text(json.dumps(summary), encoding="utf8")
    tmp.replace(path.with_suffix(".summary.json"))
    logging.info("完成 %s %s", path, summary)


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    config = sherpa.VadModelConfig()
    config.silero_vad.model = str(MODELS / "silero_vad.onnx")
    config.silero_vad.min_silence_duration = 0.45
    config.silero_vad.min_speech_duration = 0.2
    config.silero_vad.max_speech_duration = 12
    model = sherpa.OfflineRecognizer.from_sense_voice(
        model=str(MODELS / "model.int8.onnx"), tokens=str(MODELS / "tokens.txt"),
        num_threads=1, language="zh", use_itn=True)
    logging.info("SenseVoice 和人声检测就绪")
    retry = {}
    while True:
        HEARTBEAT.touch()
        for path in sorted((ROOT / "recordings").glob("*/*.mp3")):
            if not valid(path) or path.with_suffix(".summary.json").exists() or time.monotonic() < retry.get(path, 0):
                continue
            if path.stat().st_size < 1024:
                continue
            try:
                transcribe(path, model, config)
            except (ValueError, OSError, subprocess.SubprocessError):
                logging.exception("稍后重试 %s", path)
                retry[path] = time.monotonic() + 300
        time.sleep(3)


if __name__ == "__main__":
    main()
