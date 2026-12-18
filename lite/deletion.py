"""Narrow deletion interface for the read-only dashboard."""
import signal
import socket
import sys

from .settings import AUDIO, ROOT, STEM, folder, read_json

SOCKET = "/run/liveasr-delete.sock"
SUFFIXES = ("mp3", "txt", "jsonl", "meta.json", "summary.json")


def remove_record(stem):
    if not STEM.fullmatch(stem):
        return 400
    directory = folder(stem)
    if AUDIO.is_symlink() or directory.is_symlink():
        return 409
    files = {ext: directory / f"{stem}.{ext}" for ext in SUFFIXES}
    if any(p.is_symlink() or (p.exists() and not p.is_file()) for p in files.values()):
        return 409
    if not any(p.exists() for p in files.values()):
        return 404
    status = read_json(ROOT / "status.json", {})
    if status.get("file") == str(files["mp3"]) and status.get("state") in ("recording", "connecting"):
        return 409
    # The final summary is published atomically after the last transcript write.
    if files["mp3"].exists() and not files["summary.json"].exists():
        return 409
    for path in files.values():
        path.unlink(missing_ok=True)
    return 204


def request_delete(stem):
    # A socket-activated worker owns the files. The web process has no write access.
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(5)
            client.connect(SOCKET)
            client.sendall((stem + "\n").encode("ascii"))
            result = client.makefile("rb").readline(8).strip()
            if result in (b"204", b"400", b"404", b"409"):
                return int(result)
    except OSError:
        pass
    return 503


if __name__ == "__main__":
    signal.alarm(8)
    print(remove_record(sys.stdin.readline(64).strip()), flush=True)
