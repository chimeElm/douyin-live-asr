"""Authenticated scoring routes, registered behind the dashboard auth hooks."""
import secrets
import time

from flask import Blueprint, abort, jsonify, request

from . import scoring as store

routes = Blueprint("scoring", __name__, url_prefix="/scoring")


@routes.get("/settings")
def get_settings():
    cfg = store.config()
    cfg["has_key"] = bool(cfg.pop("api_key", ""))
    cfg["version"] = store.fingerprint(cfg)
    return jsonify(cfg)


@routes.post("/settings")
def set_settings():
    try:
        store.configure(request.get_json())
    except (TypeError, KeyError, ValueError, AttributeError) as exc:
        return jsonify(error=str(exc) if isinstance(exc, ValueError) else "评分设置格式有误"), 400
    return get_settings()


@routes.route("/probe", methods=["GET","POST"])
def probe():
    if request.method == "POST":
        if not store.config().get("api_key"):
            abort(409)
        (store.STORE/"probe-result.json").unlink(missing_ok=True)
        store.save_json(store.REQUESTS/"probe.json", dict(created=time.time()))
    result = store.read_json(store.STORE/"probe-result.json")
    if result and result.get("version") != store.fingerprint(store.config()):
        result = None
    return jsonify(result or dict(message="等待后台测试"))


@routes.route("/records/<stem>", methods=["GET","POST"])
def record(stem):
    if not store.STEM.fullmatch(stem):
        abort(404)
    session = next((s for s in store.catalog().values() if stem in s["members"]), None)
    if not session:
        abort(404)
    pending = store.REQUESTS/(session["id"]+".json")
    cfg = store.config()
    if request.method == "POST":
        if not ((session["closed"] or session["preview"]) and session["ready"] and cfg.get("api_key")):
            return jsonify(error="场次尚未结束、转写未完成或评分未配置"), 409
        if not pending.exists():
            store.save_json(pending, dict(nonce=secrets.token_hex(6), members=session["members"]))
    jobs = [j for j in store.versions(session["id"]) if j["members"] == session["members"]]
    summary = []
    for j in jobs:
        row = {k:j[k] for k in ("version","model","effort","created","attempts","state","next")}
        row["progress"] = len(j.get("notes", []))
        for key in ("error","report","stage"):
            if key in j:
                row[key] = j[key]
        summary.append(row)
    return jsonify(session=session, jobs=summary, requested=pending.exists(), configured=bool(cfg.get("api_key")))
