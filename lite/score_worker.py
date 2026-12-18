"""Single worker, resumable model calls, and deterministic score arithmetic."""
import json
import logging
import math
import random
import re
import subprocess
import sys
import time
from collections import Counter
from datetime import datetime
from email.utils import parsedate_to_datetime

import httpx

from . import scoring as store

MAX_RETRIES = 3
MAX_ATTEMPTS = 1 + MAX_RETRIES

LIMITS = dict(PA=12, PB=8, PC=8, PD=6, PE=6, RA=15, CA=20, CB=10)
DIMENSIONS = (("直播专业度", 40), ("话题丰富度", 30), ("直播连贯性", 30))
MARKDOWN = re.compile(r"(?m)^\s*(?:#{1,6}\s+|[-*]\s+)|\*\*|__|\x60")


class Retry(Exception):
    def __init__(self, message, delay=0):
        super().__init__(message)
        self.delay = delay


class Review(Exception):
    pass


def compact(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def decode_response(response):
    if "text/event-stream" not in response.headers.get("content-type", ""):
        obj = json.loads(response.read())
        choice = obj["choices"][0]
        message = choice["message"]
        usage = obj.get("usage") or {}
        detail = usage.get("completion_tokens_details") or {}
        thinking = (detail.get("reasoning_tokens") or message.get("reasoning")
                    or message.get("reasoning_content"))
        return message["content"], thinking, choice.get("finish_reason")
    parts = []
    thinking = False
    finish = None
    for line in response.iter_lines():
        if not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if data == "[DONE]":
            break
        obj = json.loads(data)
        if obj.get("error"):
            raise Retry("模型流式返回暂时中断")
        usage = obj.get("usage") or {}
        thinking |= bool((usage.get("completion_tokens_details") or {}).get("reasoning_tokens"))
        for choice in obj.get("choices", []):
            delta = choice.get("delta") or {}
            thinking |= bool(delta.get("reasoning") or delta.get("reasoning_content"))
            if delta.get("content"):
                parts.append(delta["content"])
            finish = choice.get("finish_reason") or finish
    if not finish:
        raise Retry("模型流式回复未正常结束")
    return "".join(parts), thinking, finish


def request(cfg, system, data):
    payload = dict(model=cfg["model"], reasoning_effort=cfg["effort"], stream=True,
                   response_format={"type": "json_object"},
                   messages=[dict(role="system", content=system), dict(role="user", content=compact(data))])
    if store.official_deepseek(cfg["url"]):
        payload["thinking"] = {"type": "enabled"}
    headers = {"Authorization": "Bearer " + cfg["api_key"]}
    timeout = httpx.Timeout(cfg["timeout"], connect=45, write=60)
    try:
        with httpx.stream("POST", cfg["url"], headers=headers, json=payload, timeout=timeout) as response:
            if response.status_code in (408, 409, 425, 429) or response.status_code >= 500:
                retry_after = response.headers.get("retry-after", "")
                try:
                    delay = float(retry_after)
                except ValueError:
                    try:
                        delay = parsedate_to_datetime(retry_after).timestamp() - time.time()
                    except (TypeError, ValueError, OverflowError):
                        delay = 0
                raise Retry(f"模型暂时不可用（HTTP {response.status_code}）",
                            delay if math.isfinite(delay) else 0)
            if not response.is_success:
                raise Review(f"模型请求被拒绝（HTTP {response.status_code}），请检查地址、密钥、模型或思考档位")
            content, thinking, finish = decode_response(response)
        if finish == "length":
            raise Review("模型达到服务商生成上限，请检查所选模型的输出限制或思考档位")
        if not thinking:
            raise Review("接口未返回深度思考标志，请检查模型和思考档位")
        return json.loads(content)
    except httpx.RequestError as exc:
        raise Retry("模型连接失败或超时（" + type(exc).__name__ + "）") from None
    except (KeyError, IndexError, TypeError, ValueError):
        raise Retry("模型未返回有效 JSON") from None


def events_for(session):
    result = {}
    for fragment, stem in enumerate(session["members"], 1):
        with store.record_file(stem, "jsonl").open(encoding="utf8") as f:
            for number, line in enumerate(f, 1):
                event = json.loads(line)
                if event["type"] not in ("speech", "pause"):
                    continue
                event["fragment"] = fragment
                event["id"] = f"{fragment}.{number}"
                result[event["id"]] = event
    return result


def evidence(ids, events, limit=60):
    if not isinstance(ids, list) or len(ids) > limit or any(
            not isinstance(i, str) or i not in events for i in ids):
        raise ValueError("证据编号无效或过多")
    if len(ids) != len(set(ids)):
        raise ValueError("证据编号有重复")
    return [dict(id=i, time=events[i]["time"], text=events[i]["text"]) for i in ids]


def spans(obj, key, events):
    """Validate distinct episodes and derive duration from the source timeline."""
    used = set()
    result = []
    for item in obj[key]:
        ids = item["ids"]
        evidence(ids, events, 500)
        if not ids or used.intersection(ids) or any(events[i]["type"] != "speech" for i in ids):
            raise ValueError("扣分事件重复或格式有误")
        used.update(ids)
        timestamps = [datetime.fromisoformat(events[i]["time"]).timestamp() for i in ids]
        end = max(t + events[i]["end"] - events[i]["start"] for i, t in zip(ids, timestamps))
        result.append((item, ids, timestamps, end-min(timestamps)))
    return result


def clean(value, max_len):
    if not isinstance(value, str) or not value.strip() or len(value) > max_len:
        raise ValueError("说明为空或超长")
    return " ".join(MARKDOWN.sub("", value).split())


def validate_report(obj, events, session):
    if obj["status"] in ("industry_mismatch", "insufficient"):
        return dict(status=obj["status"], reason=clean(obj["reason"], 250))
    if obj["status"] != "scored":
        raise ValueError("评分状态无效")
    detail = {}
    for key, limit in LIMITS.items():
        row = obj["scores"][key]
        score = row["score"]
        if type(score) is not int or not 0 <= score <= limit:
            raise ValueError(key + " 超出分值范围")
        detail[key] = dict(score=score, reason=clean(row["reason"], 320),
                           evidence=evidence(row["ids"], events, 12))
    pauses = {i: e for i, e in events.items() if e["type"] == "pause"}
    allowed = obj["operation_pauses"]
    operation_ids = [row["id"] for row in allowed]
    evidence(operation_ids, pauses, len(pauses))
    allowed_evidence = []
    for row in allowed:
        event = pauses[row["id"]]
        proof = evidence(row["ids"], events, 4)
        if not proof or any(events[p["id"]]["type"] != "speech"
                            or events[p["id"]]["fragment"] != event["fragment"]
                            or min(abs(events[p["id"]]["end"] - event["start"]),
                                   abs(events[p["id"]]["start"] - event["end"])) > 15 for p in proof):
            raise ValueError("操作停顿需要同分片的邻近口播证据")
        allowed_evidence.append(dict(time=event["time"], seconds=event["duration"],
                                     exempt=event["duration"] <= 10, evidence=proof))
    bad = [i for i, e in pauses.items() if (i in operation_ids and e["duration"] > 10)
           or (i not in operation_ids and e["duration"] >= 7)]
    long = sum(events[i]["duration"] >= 10 for i in bad)
    bands = (0, 6) if len(bad) >= 6 or long >= 2 else (7, 13) if len(bad) >= 3 or long else (
        (14, 19) if bad or len(operation_ids) >= 4 else (20, 20))
    detail["CA"]["score"] = min(max(detail["CA"]["score"], bands[0]), bands[1])
    detail["CA"]["reason"] = f"不允许停顿 {len(bad)} 次，至少 10 秒的有 {long} 次。"
    detail["CA"]["evidence"] = evidence(sorted(bad, key=lambda i: pauses[i]["duration"], reverse=True)[:12], events)
    off = spans(obj, "offtopic", events)
    repeat = spans(obj, "repeats", events)
    filler = Counter()
    repetition = 0
    repetition_ids = []
    for item, ids, times, _ in repeat:
        kind = item["kind"]
        if kind == "filler":
            filler[clean(item["label"], 80)] += len(ids)
        elif kind in ("functional", "pitch"):
            times.sort()
            for index in range(2, len(times)):
                if times[index] - times[index-2] <= 300:
                    repetition += 1 if kind == "functional" else 2
        else:
            raise ValueError("重复类型无效")
        repetition_ids.extend(ids)
    repetition += sum(n // 5 for n in filler.values())
    deduction = 0
    for _, ids, times, length in off:
        if len({events[i]["fragment"] for i in ids}) != 1 or (
                len(times) > 1 and max(b-a for a,b in zip(sorted(times),sorted(times)[1:])) > 30):
            raise ValueError("离题事件跨越不连续语音")
        deduction += 4 if length >= 60 else 2 if length >= 30 or len(off) >= 3 else 0
    detail["PF"] = dict(score=-min(8, deduction), reason=f"识别到 {len(off)} 段离题口播。",
                        evidence=evidence([i for _,ids,_,_ in off for i in ids][:12], events))
    detail["RB"] = dict(score=max(0, 15-repetition), reason=f"重复和填充话术累计扣 {min(15,repetition)} 分。",
                        evidence=evidence(repetition_ids[:12], events))
    a = max(0, sum(detail[k]["score"] for k in ("PA","PB","PC","PD","PE","PF")))
    b = detail["RA"]["score"] + detail["RB"]["score"]
    c = detail["CA"]["score"] + detail["CB"]["score"]
    return dict(status="scored", total=a+b+c, dimensions=[a,b,c], detail=detail,
                pauses=dict(total=len(pauses), excluded=allowed_evidence, invalid=len(bad), long=long,
                            invalid_per_hour=round(len(bad)*3600/max(1,session["seconds"]), 2)),
                highlight=clean(obj["highlight"], 350), losses=clean(obj["losses"], 550),
                advice=clean(obj["advice"], 650))


TIMELINE_FORMAT = (
    "每行包含证据编号、北京时间、内容，三列以制表符分隔。"
    "第三列以「（停顿」开头的是实际停顿及秒数，其他行是原始口播。"
    "编号点号左侧是录音分片，分片之间的空档不算停顿。"
    "口播时间是发声起点，相邻两行的时间差不等于静默。"
)


def timeline_line(event):
    text = event["text"].replace("\r", " ").replace("\n", " ").replace("\t", " ")
    return f"{event['id']}\t{event['time'][11:19]}\t{text}"


def timeline(events):
    return "\n".join(timeline_line(event) for event in events)


def job_path(job):
    return store.JOBS / (job["id"] + "." + job["version"] + ".json")


def persist(job):
    if job["state"] != "stopped" and job["created"] <= store.stopped_at(job["id"]):
        raise InterruptedError("评分已停止")
    if not all(store.record_file(stem, "summary.json").exists() for stem in job["members"]):
        raise FileNotFoundError
    store.save_json(job_path(job), job)


def scoring_payload(session, events):
    return dict(stage="evaluate", seconds=session["seconds"], fragments=len(session["members"]),
                timeline_format=TIMELINE_FORMAT,
                pause_count=sum(e["type"] == "pause" for e in events),
                schema=dict(status="scored|industry_mismatch|insufficient", reason="when not scored",
                            scores={k:dict(score=v,reason="",ids=[]) for k,v in LIMITS.items()},
                            operation_pauses=[dict(id="pauseID",ids=["speechID"])],
                            offtopic=[dict(ids=["speechID"])],
                            repeats=[dict(kind="filler|functional|pitch",label="",ids=["speechID"])],
                            highlight="",losses="",advice=""))


def evaluate(job, session, cfg):
    events = events_for(session)
    if sum(e["type"] == "speech" for e in events.values()) < 5:
        return dict(status="insufficient", reason="有效口播太少，无法公平评分。")
    full = list(events.values())
    payload = scoring_payload(session, full)
    payload.update(source=timeline(full), source_complete=True)
    job["stage"] = "审阅整场并评分"
    persist(job)
    instructions = (
        cfg["prompt"] + "\n本系统只执行整场评价。source 已含完整时间轴，列定义见 timeline_format。"
        "请根据 source 输出一次结构化整场报告。每项保留 1 至 4 个最有判别力的证据编号，"
        "扣分事件应列出程序计算所需的证据编号。请控制推理篇幅，优先完整返回最终 JSON。"
    )
    obj = request(cfg, instructions, payload)
    try:
        return validate_report(obj, events, session)
    except (TypeError, ValueError, KeyError, AttributeError) as exc:
        raise Review("评分未通过结构或证据校验：" + str(exc)[:160]) from None


def short_report(report, session, template):
    if report["status"] != "scored":
        return report["reason"]
    seconds = round(session["seconds"])
    duration = f"{seconds//3600}小时{seconds//60%60:02d}分{seconds%60:02d}秒" if seconds >= 3600 else (
        f"{seconds//60}分{seconds%60:02d}秒")
    values = dict(date=store.parse_time(session["start"]), duration=duration, total=report["total"],
                  professional=report["dimensions"][0], richness=report["dimensions"][1],
                  continuity=report["dimensions"][2], highlight=report["highlight"],
                  losses=report["losses"], advice=report["advice"])
    return MARKDOWN.sub("", re.sub(r"\{(\w+)\}", lambda m: str(values.get(m[1], m[0])), template)).strip()


def new_job(session, cfg, version, digest, now):
    profile = {k: cfg[k] for k in store.DEFAULT if k not in ("enabled","api_key")}
    return dict(id=session["id"], version=version, digest=digest, members=session["members"],
                config_version=store.fingerprint(cfg), model=cfg["model"], effort=cfg["effort"],
                created=now, attempts=0, state="queued", next=0, profile=profile)


def run_job(job, session, cfg):
    job.pop("notes", None)
    job.pop("note_format", None)
    job.pop("error", None)
    job.update(state="running", attempts=job["attempts"]+1)
    persist(job)
    try:
        report = evaluate(job, session, cfg)
        report["copy"] = short_report(report, session, cfg["template"])
        job.update(state="done", report=report)
        job.pop("notes", None)
        job.pop("error", None)
    except Review as exc:
        job.update(state="review", error=str(exc))
    except (Retry, ValueError) as exc:
        delay = getattr(exc, "delay", 0)
        if job["attempts"] >= MAX_ATTEMPTS:
            job.update(state="review", error=str(exc))
        else:
            delay = min(21600, max(delay, min(1800, 45*2**(job["attempts"]-1)) + random.uniform(0,20)))
            job.update(state="waiting", next=time.time()+delay, error=str(exc))
    if job["state"] in ("done", "review"):
        job.pop("profile", None)
        job.pop("notes", None)
        job.pop("stage", None)
    persist(job)


def observe():
    path = store.STORE / "offline.json"
    status = store.read_json(store.ROOT / "status.json", {})
    state = status.get("state")
    if state in ("recording","connecting","closed","unknown"):
        path.unlink(missing_ok=True)
    if state != "offline":
        return
    room = status["room"].rsplit("/", 1)[-1]
    old = store.read_json(path, {})
    same_room = old.get("room") == room
    if old.get("time") != status.get("time") or "since" not in old:
        observed = datetime.fromisoformat(status["time"]).timestamp()
        prior = old.get("since")
        if prior is None and same_room and old.get("time"):
            prior = datetime.fromisoformat(old["time"]).timestamp()
        count = min(2, old.get("count", 0)+1) if same_room else 1
        store.save_json(path, dict(room=room, time=status["time"], count=count,
                                   since=prior if same_room and prior else observed))


def tick():
    observe()
    cfg = store.config()
    sessions = store.catalog()
    now = time.time()
    if not cfg.get("api_key") or not cfg["prompt"]:
        return
    test = store.REQUESTS / "probe.json"
    if test.exists():
        try:
            request(cfg, "Return JSON only.", dict(test="Return an object with ok equal to true."))
            result = dict(ok=True, message="连接成功，接口已返回深度思考标志")
        except (Retry, Review) as exc:
            result = dict(ok=False, message=str(exc))
        result["version"] = store.fingerprint(cfg)
        store.save_json(store.STORE/"probe-result.json", result)
        test.unlink(missing_ok=True)
        return
    for session in sorted(sessions.values(), key=lambda s: s["end"], reverse=True):
        path = store.REQUESTS / (session["id"] + ".json")
        manual = store.read_json(path)
        stop = store.stopped_at(session["id"])
        if manual and manual.get("created", 0) <= stop and stop:
            manual = None
        jobs = store.versions(session["id"])
        for job in jobs:
            if store.job_stopped(job):
                mark_stopped(job)
            elif job["state"] in store.ACTIVE and job["members"] != session["members"]:
                job.update(state="review", error="复播后已有新分片，请按合并后的场次评分")
                job.pop("stage", None)
                job.pop("profile", None)
                persist(job)
        is_manual = bool(manual or any(j.get("manual") and j["state"] in ("queued","running","waiting")
                                       for j in jobs))
        if not (session["closed"] or (is_manual and session["preview"])) or not session["ready"]:
            continue
        version = store.fingerprint(cfg)
        pending = next((j for j in jobs if j["state"] in ("running","queued","waiting")
                        and j["members"] == session["members"]), None)
        if pending and pending["next"] <= now:
            profile = {**cfg, **(pending.get("profile") or {})}
            if pending["digest"] == store.input_digest(session["members"]):
                if profile["url"] == cfg["url"]:
                    profile = {**profile, "api_key": cfg["api_key"]}
                else:
                    pending.update(state="review", error="原评分服务设置已变更，请重新提交")
                    persist(pending)
                    return
                supervise(pending)
                return
            pending.update(state="review", error="场次转写发生变化，请重新提交")
            persist(pending)
            return
        if pending and not manual:
            continue
        if not manual and (stop or not cfg["enabled"] or not session["automatic"] or
                           any(j["members"] == session["members"] for j in jobs)):
            continue
        digest = store.input_digest(session["members"])
        nonce = str(manual["nonce"]) if manual else "auto"
        job = new_job(session, cfg, version+"-"+nonce, digest, now)
        job["manual"] = bool(manual)
        if not job_path(job).exists():
            persist(job)
        path.unlink(missing_ok=True)
        return


def mark_stopped(job):
    job.update(state="stopped", error="已手动停止")
    for key in ("stage", "notes", "profile"):
        job.pop(key, None)
    if job_path(job).exists():
        persist(job)


def supervise(job):
    if job["attempts"] >= MAX_ATTEMPTS:
        job.update(state="review", error="已达到自动重试上限，请手动重新开始评分")
        for key in ("profile", "stage"):
            job.pop(key, None)
        persist(job)
        return
    # A dedicated process can be stopped even while waiting for HTTP headers or a stream chunk.
    with subprocess.Popen([sys.executable, "-m", "lite.score_worker", "--job", str(job_path(job))]) as child:
        while True:
            if store.job_stopped(job):
                if child.poll() is None:
                    child.terminate()
                    try:
                        child.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        child.kill()
                        child.wait()
                current = store.read_json(job_path(job))
                if current and current["state"] in store.ACTIVE:
                    mark_stopped(current)
                return
            try:
                code = child.wait(timeout=0.5)
            except subprocess.TimeoutExpired:
                continue
            if code and not store.job_stopped(job):
                current = store.read_json(job_path(job))
                if current and current["state"] in store.ACTIVE:
                    if current["attempts"] >= MAX_ATTEMPTS:
                        current.update(state="review", error="评分进程异常结束，已达到自动重试上限")
                        for key in ("profile", "stage"):
                            current.pop(key, None)
                    else:
                        current.update(state="waiting", next=time.time()+60, error="评分进程异常结束")
                    persist(current)
            return


def run_child(path):
    job = store.read_json(store.JOBS / path)
    if not job or store.job_stopped(job):
        return
    session = store.catalog().get(job["id"])
    if not session or session["members"] != job["members"]:
        return
    current = store.config()
    profile = {**current, **(job.get("profile") or {})}
    if profile["url"] != current["url"]:
        return
    profile["api_key"] = current["api_key"]
    try:
        run_job(job, session, profile)
    except InterruptedError:
        pass


def main():
    logging.basicConfig(level=logging.INFO)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    while True:
        try:
            tick()
        except Exception as exc:
            logging.error("Scoring cycle failed (%s)", type(exc).__name__)
        time.sleep(10)


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--job":
        from pathlib import Path
        run_child(Path(sys.argv[2]).name)
    else:
        main()
