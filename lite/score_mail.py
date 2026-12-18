"""Send completed scoring reports via the privately configured SMTP account."""
import hashlib
import logging
import smtplib
import ssl
import time
from datetime import datetime
from email.message import EmailMessage
from html import escape
from urllib.parse import urlencode

from . import scoring as store


def message(job, cfg):
    subject_time = datetime.strptime(job["id"].split("_", 1)[1], "%Y%m%d_%H%M%S")
    digest = hashlib.sha256((job["id"] + "/" + job["version"]).encode()).hexdigest()[:32]
    link = cfg["dashboard"].rstrip("/") + "/?" + urlencode(dict(score=job["id"], version=job["version"]))
    report = job["report"]["copy"]
    msg = EmailMessage()
    msg["From"], msg["To"] = cfg["from"], cfg["to"]
    total = job["report"].get("total")
    score = f"｜{total}/100" if total is not None else ""
    msg["Subject"] = f"黄金珠宝直播评分｜{subject_time:%Y-%m-%d %H:%M}{score}"
    msg["Message-ID"] = f"<liveasr-{digest}@{cfg['from'].rsplit('@',1)[-1]}>"
    msg.set_content(report + "\n\n打开后台一键复制\n" + link)
    msg.add_alternative(
        '<html lang="zh-CN"><body><div style="white-space:pre-wrap">' +
        escape(report).replace("\n", "<br>") +
        '</div><p><a style="background:#245bd0;color:#fff;padding:8px 12px;border-radius:4px" href="' +
        escape(link, quote=True) + '">打开后台一键复制</a></p></body></html>', subtype="html")
    return msg


def main():
    logging.basicConfig(level=logging.INFO)
    cfg = store.read_json(store.STORE / "mail.private.json")
    if not cfg or not cfg.get("enabled"):
        return
    delivery = store.STORE / "delivery"
    for path in sorted(store.JOBS.glob("*.json")):
        job = store.read_json(path, {}) or {}
        if (job.get("state") != "done" or job.get("report", {}).get("status") not in ("scored", "text")
                or job.get("created", 0) < cfg.get("since", 0)):
            continue
        marker = delivery / path.name
        state = store.read_json(marker, {})
        if state.get("sent") or state.get("next", 0) > time.time():
            continue
        attempts = state.get("attempts", 0) + 1
        try:
            with smtplib.SMTP_SSL(cfg["host"], cfg["port"], timeout=30,
                                  context=ssl.create_default_context()) as connection:
                connection.login(cfg["from"], cfg["password"])
                connection.send_message(message(job, cfg))
                # Persist before QUIT. A lost QUIT response does not justify resending.
                store.save_json(marker, dict(sent=True, time=time.time(), attempts=attempts,
                                             members=job["members"]))
            logging.info("Scoring email accepted for %s", job["id"])
        except (OSError, smtplib.SMTPException) as exc:
            if (store.read_json(marker, {}) or {}).get("sent"):
                continue
            delay = min(3600, 60*2**min(attempts-1, 6))
            store.save_json(marker, dict(attempts=attempts, next=time.time()+delay,
                                         members=job["members"]))
            logging.warning("Scoring email deferred (%s, SMTP %s)", type(exc).__name__,
                            getattr(exc, "smtp_code", "-"))


if __name__ == "__main__":
    main()
