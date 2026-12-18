"""Authenticated dashboard. The web user only has read access to recordings."""
import hashlib
import json
import os
import re
from io import BytesIO
import secrets
import shutil
import tempfile
import time
from urllib.parse import urlencode
from datetime import timedelta
from pathlib import Path

from flask import Flask, abort, jsonify, redirect, render_template, request, send_file, session

from .deletion import request_delete
from .score_web import routes as score_routes
from .scoring import discard as discard_scores
from .settings import ROOT, AUDIO, CONFIG, STEM, folder, settings, read_json, validate

app = Flask(__name__)
app.config.update(SECRET_KEY=os.environ["SECRET_KEY"], SESSION_COOKIE_SAMESITE="Strict",
                  SESSION_COOKIE_HTTPONLY=True, PERMANENT_SESSION_LIFETIME=timedelta(hours=12),
                  SESSION_REFRESH_EACH_REQUEST=False, MAX_CONTENT_LENGTH=8192)
app.register_blueprint(score_routes)
HASH = os.environ["LOGIN_HASH"]
EXT = ("mp3", "txt", "jsonl", "summary.json")


@app.after_request
def headers(response):
    response.headers.update({
        "Cache-Control": "private, no-store",
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
        "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'; object-src 'none'"
    })
    return response


@app.before_request
def auth():
    if request.endpoint == "scoring.set_settings":
        request.max_content_length = 180000
    if request.endpoint in ("login", "static"):
        return
    if not session.get("csrf"):
        if request.path == "/":
            return render_template("login.html")
        abort(401)
    if request.method == "POST" and not secrets.compare_digest(
            request.headers.get("X-CSRF", "").encode(), session["csrf"].encode()):
        abort(403)


@app.post("/login")
def login():
    digest = hashlib.sha256(request.form.get("key", "").strip().encode()).hexdigest()
    report = {k:request.form.get(k, "") for k in ("score","version")}
    if not STEM.fullmatch(report["score"]) or not re.fullmatch(r"[a-zA-Z0-9-]{1,80}", report["version"]):
        report = {}
    if not secrets.compare_digest(digest, HASH):
        return render_template("login.html", error=True, report=report), 401
    session.clear()
    session.permanent = True
    session["csrf"] = secrets.token_hex(24)
    return redirect("/?" + urlencode(report) if report else "/", 303)


@app.post("/logout")
def logout():
    session.clear()
    return "", 204


@app.get("/")
def home():
    return render_template("home.html")


@app.post("/settings")
def save():
    try:
        data = validate(request.get_json())
    except ValueError:
        abort(400)
    with tempfile.NamedTemporaryFile(dir=CONFIG.parent, delete=False, mode="w") as f:
        json.dump(data, f)
    os.chmod(f.name, 0o640)
    os.replace(f.name, CONFIG)
    return jsonify(data)


def recent(path, seconds):
    return path.exists() and time.time() - path.stat().st_mtime < seconds


@app.get("/state")
def state():
    s = read_json(ROOT / "status.json", {})
    active = Path(s.pop("file", "")).stem
    if not recent(ROOT / "status.json", max(90, settings()["interval"]+60)):
        s["state"] = "stale"
    items = {}
    for path in AUDIO.glob("*/*"):
        stem, _, ext = path.name.partition(".")
        if (ext not in EXT or not STEM.fullmatch(stem) or path.parent != folder(stem)
                or path.parent.is_symlink() or path.is_symlink() or not path.is_file()):
            continue
        if stem not in items:
            meta = read_json(path.with_name(stem+".meta.json"), {})
            items[stem] = dict(id=stem, files=[], anchor=meta.get("anchor"), bitrate=meta.get("bitrate", 32),
                               live=active == stem and s.get("state") == "recording")
        item = items[stem]
        item["files"].append(ext)
        if ext == "mp3":
            item["size"] = path.stat().st_size
        if ext == "summary.json":
            item["summary"] = read_json(path, {})
    usage = shutil.disk_usage(ROOT)
    return jsonify(state=s, asr=recent(ROOT/"asr.heartbeat", 90), config=settings(),
                   free=usage.free, total=usage.total,
                   items=sorted(items.values(), key=lambda row: row["id"].split("_", 1)[1], reverse=True))


@app.post("/records/<stem>/delete")
def delete_record(stem):
    if not STEM.fullmatch(stem) or request.get_json() != {"confirm": stem}:
        abort(400)
    code = request_delete(stem)
    if code != 204:
        abort(code)
    discard_scores(stem)
    return "", 204


def transcript(raw):
    """Match desktop exports: timestamped speech, separate pause lines."""
    pause = re.compile(r"(?:\[\d{2}:\d{2}:\d{2}\] )?（停顿(\d+(?:\.\d+)?)秒）")
    lines = []
    for line in raw.splitlines():
        match = pause.fullmatch(line)
        if match:
            line = f"（停顿{float(match[1]):.1f}秒）"
        lines.append(line)
    return ("\r\n".join(lines) + "\r\n").encode("utf8")


@app.get("/file/<stem>/<ext>")
def download(stem, ext):
    if not STEM.fullmatch(stem) or ext not in ("txt", "jsonl"):
        abort(404)
    path = folder(stem) / (stem+"."+ext)
    if path.parent.is_symlink() or path.is_symlink() or not path.is_file():
        abort(404)
    if ext == "txt":
        content = transcript(path.read_text(encoding="utf8"))
        return send_file(BytesIO(content), mimetype="text/plain", as_attachment=True,
                         download_name=stem+"_transcript.txt")
    if "download" in request.args:
        abort(404)
    return send_file(path, mimetype="application/x-ndjson", conditional=True)
