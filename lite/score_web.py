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
    stop = store.stopped_at(session["id"])
    queued = store.read_json(pending, {}) or {}
    jobs = store.versions(session["id"])
    requested = bool(queued and (not stop or queued.get("created", 0) > stop))
    active = requested or any(j["state"] in store.ACTIVE and not store.job_stopped(j) for j in jobs)
    if request.method == "POST":
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            abort(400)
        action = data.get("action", "start")
        if action == "stop":
            if not active:
                return jsonify(error="当前没有可停止的评分任务"), 409
            stop = time.time()
            store.save_json(store.STOPS/(session["id"]+".json"),
                            dict(created=stop, members=session["members"]))
            requested = active = False
        elif action == "start":
            if not ((session["closed"] or session["preview"]) and session["ready"] and cfg.get("api_key")):
                return jsonify(error="场次尚未结束、转写未完成或评分未配置"), 409
            if not active:
                store.save_json(pending, dict(nonce=secrets.token_hex(6), members=session["members"],
                                              created=time.time()))
                requested = active = True
        else:
            abort(400)
    summary = []
    for j in jobs:
        if j["members"] != session["members"]:
            continue
        row = {k:j[k] for k in ("version","model","effort","created","attempts","state","next")}
        for key in ("error","report","stage"):
            if key in j:
                row[key] = j[key]
        if store.job_stopped(j):
            row.update(state="stopped", error="已手动停止")
            row.pop("stage", None)
        summary.append(row)
    return jsonify(session=session, jobs=summary, requested=requested, active=active,
                   stopped=bool(stop and not active and not any(j["created"] > stop for j in jobs)),
                   configured=bool(cfg.get("api_key")))
