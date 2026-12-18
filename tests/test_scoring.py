import importlib.util
import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock, patch

from lite import score_mail, scoring, settings, score_worker as worker


class ScoringTests(unittest.TestCase):
    def test_hour_window(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            room = "123"
            date = root / "recordings" / "2026-01-01"
            date.mkdir(parents=True)
            # First session ends 10:10 and resumes 11:09. The next starts after the window.
            stems = [f"{room}_20260101_{t}" for t in ("100000", "110900", "122000")]
            for stem in stems:
                (date / (stem+".summary.json")).write_text('{"seconds":600}')
                (date / (stem+".jsonl")).touch()
            with patch.multiple(scoring, ROOT=root, STORE=root, AUDIO=date.parent,
                                settings=lambda: {"room":room}), patch.object(settings, "AUDIO", date.parent):
                result = scoring.catalog(scoring.start_time(stems[-1])+8000)
                self.assertEqual(result[stems[0]]["members"], stems[:2])
                self.assertEqual(result[stems[0]]["seconds"], 1200)
                self.assertTrue(result[stems[0]]["automatic"])
                self.assertEqual(result[stems[-1]]["members"], stems[2:])
                self.assertFalse(result[stems[-1]]["automatic"])

    def test_pause_and_repeat_deductions(self):
        def event(offset, duration, kind):
            return dict(type=kind, time=datetime.fromtimestamp(1760000000+offset).isoformat(),
                        start=offset, end=offset+duration,duration=duration,text="语音",fragment=1)
        events = {str(i):event(i*20, 3, "speech") for i in range(5)}
        events["p1"] = event(95, 12, "pause")
        events["p2"] = event(81, 10, "pause")
        data = dict(status="scored", scores={key:dict(score=value,reason="依据",ids=["0"])
                    for key,value in worker.LIMITS.items()},
                    operation_pauses=[dict(id="p2",ids=["4"])], offtopic=[],
                    repeats=[dict(kind="pitch",label="介绍",ids=["0","1","2"])],
                    highlight="亮点", losses="失分", advice="改进")
        result = worker.validate_report(data, events, dict(seconds=120))
        self.assertEqual(result["detail"]["CA"]["score"],13)
        self.assertEqual(result["detail"]["RB"]["score"],13)
        self.assertEqual(result["total"],91)
        self.assertEqual(result["pauses"]["invalid"],1)
        data["scores"]["PA"]["ids"] = ["missing"]
        with self.assertRaises(ValueError):
            worker.validate_report(data, events, dict(seconds=120))

    @patch("lite.score_worker.httpx.stream")
    def test_retry_and_reasoning(self, post):
        post.return_value.__enter__.return_value = Mock(status_code=429, headers={"retry-after":"125"})
        cfg = dict(scoring.DEFAULT, api_key="test",effort="high",timeout=900)
        with self.assertRaises(worker.Retry) as exc:
            worker.request(cfg, "test", {})
        self.assertEqual(exc.exception.delay,125)
        payload = post.call_args.kwargs["json"]
        self.assertEqual(payload["reasoning_effort"],"high")
        self.assertEqual(post.call_args.kwargs["timeout"].read,900)


    def test_email_body_and_link(self):
        job = dict(id="123_20260101_123456", version="ab-auto", report=dict(
            copy="总分 85/100\n\n主要失分\n<script>语音转写</script>", total=85
        ))
        cfg = {"from":"sender@example.com", "to":"recipient@example.com",
               "dashboard":"http://example.com"}
        message = score_mail.message(job, cfg)
        self.assertIn("2026-01-01 12:34", message["Subject"])
        text, html = list(message.iter_parts())
        self.assertIn(job["report"]["copy"], text.get_content())
        self.assertNotIn("<script>", html.get_content())
        self.assertIn("version=ab-auto", html.get_content())


    def test_stream_with_reasoning(self):
        response = Mock(headers={"content-type":"text/event-stream"})
        response.iter_lines.return_value = iter((
            'data: {"choices":[{"delta":{"reasoning":"independent reasoning"}}]}',
            'data: {"choices":[{"delta":{"content":"{}"},"finish_reason":"stop"}]}',
            'data: [DONE]',
        ))
        self.assertEqual(worker.decode_response(response), ("{}", True, "stop"))

    def test_mail_does_not_resend_accepted_score(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            jobs = root / "jobs"
            job = dict(id="123_20260101_123456", version="ab-auto", state="done", created=10,
                       members=["123_20260101_123456"],
                       report=dict(status="scored", copy="总分 85/100", total=85))
            cfg = dict(enabled=True, host="smtp.example.com", port=465, password="dummy",
                       dashboard="https://example.com",
                       **{"from":"sender@example.com","to":"receiver@example.com"})
            scoring.save_json(root / "mail.private.json", cfg)
            scoring.save_json(jobs / "score.json", job)
            with patch.multiple(scoring, STORE=root, JOBS=jobs), patch("lite.score_mail.smtplib.SMTP_SSL") as smtp:
                score_mail.main()
                score_mail.main()
                smtp.return_value.__enter__.return_value.send_message.assert_called_once()
                self.assertTrue(scoring.read_json(root/"delivery"/"score.json")["sent"])

    def test_automatic_scoring_after_one_confirmed_minute(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            date = root / "recordings" / "2026-01-01"
            date.mkdir(parents=True)
            stem = "123_20260101_100000"
            end = scoring.start_time(stem) + 600
            (date / (stem+".summary.json")).write_text('{"seconds":600}')
            (date / (stem+".jsonl")).touch()
            scoring.save_json(root/"status.json", dict(state="offline", room="https://live.douyin.com/123"))
            with patch.multiple(scoring, ROOT=root, STORE=root, AUDIO=date.parent,
                                settings=lambda: {"room":"123"}), patch.object(settings, "AUDIO", date.parent):
                scoring.save_json(root/"offline.json", dict(room="123", since=end, count=2))
                self.assertFalse(scoring.catalog(end+59)[stem]["automatic"])
                self.assertTrue(scoring.catalog(end+60)[stem]["automatic"])
                scoring.save_json(root/"offline.json", dict(room="123", since=end, count=1))
                self.assertFalse(scoring.catalog(end+61)[stem]["automatic"])
                (date / (stem+".jsonl")).unlink()
                self.assertFalse(scoring.catalog(end+61)[stem]["ready"])

    @patch("lite.score_worker.persist")
    @patch("lite.score_worker.request")
    @patch("lite.score_worker.events_for")
    def test_compact_session_only_calls_model_once(self, load, request, persist):
        events = {
            f"1.{i}":dict(id=f"1.{i}", time=f"2026-01-01T10:00:0{i}.125", fragment=1,
                          type="speech" if i<6 else "pause", start=i, end=i+0.8,
                          duration=0.8, text=f"完整口播{i}" if i<6 else "（停顿0.8秒）")
            for i in range(1,7)
        }
        load.return_value = events
        request.return_value = {"status":"industry_mismatch", "reason":"示例"}
        session = {"members":["123_20260101_100000"], "seconds":8}
        cfg = dict(scoring.DEFAULT, prompt="test")
        report = worker.evaluate({}, session, cfg)
        self.assertEqual(report["status"], "industry_mismatch")
        request.assert_called_once()
        payload = request.call_args.args[2]
        self.assertTrue(payload["source_complete"])
        self.assertEqual(len(payload["source"].splitlines()),len(events))
        for event in events.values():
            self.assertIn(event["text"],payload["source"])
            self.assertIn(event["id"],payload["source"])
        self.assertNotIn("2026-01-01",payload["source"])
        self.assertNotIn('"fragment":',payload["source"])

    def test_official_deepseek_leaves_generation_budget_to_provider(self):
        cfg = dict(scoring.DEFAULT, url="https://api.deepseek.com/chat/completions",
                   model="deepseek-flash", api_key="test", max_tokens=300000)
        with patch("lite.score_worker.httpx.stream") as stream:
            stream.return_value.__enter__.return_value = Mock(
                is_success=True, status_code=200, headers={"content-type":"application/json"},
                read=lambda: b'{"choices":[{"message":{"content":"{}","reasoning_content":"test"},"finish_reason":"stop"}]}')
            self.assertEqual(worker.request(cfg, "test", {}), {})
            payload = stream.call_args.kwargs["json"]
            self.assertNotIn("max_tokens", payload)
            self.assertEqual(payload["thinking"], {"type":"enabled"})

    def test_stopped_job_terminates_inflight_process(self):
        job = dict(id="123_20260101_100000", version="test-auto", state="running", created=1, attempts=1)
        with patch("lite.score_worker.subprocess.Popen") as spawn, \
                patch.object(scoring, "stopped_at", return_value=2), \
                patch.object(scoring, "read_json", return_value=job), \
                patch.object(worker, "mark_stopped") as finish:
            child = spawn.return_value.__enter__.return_value
            child.poll.return_value = None
            worker.supervise(job)
            child.terminate.assert_called_once()
            finish.assert_called_once_with(job)
            self.assertFalse(scoring.job_stopped(dict(job, created=3)))


    @unittest.skipUnless(importlib.util.find_spec("flask"), "Flask optional")
    def test_start_and_stop_requests(self):
        from flask import Flask
        from lite.score_web import routes
        app = Flask(__name__)
        app.register_blueprint(routes)
        client = app.test_client()
        stem = "123_20260101_100000"
        item = dict(id=stem, members=[stem], closed=True, ready=True)
        route = "/scoring/records/" + stem
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with patch.multiple(scoring, REQUESTS=root/"requests", STOPS=root/"stops",
                                catalog=lambda: {stem:item}, config=lambda: {"api_key":"test"},
                                versions=lambda _: []):
                self.assertTrue(client.post(route,json={"action":"start"}).json["active"])
                state = client.post(route,json={"action":"stop"}).json
                self.assertTrue(state["stopped"])
                self.assertFalse(client.get(route).json["active"])
                self.assertTrue(client.post(route,json={"action":"start"}).json["active"])
                self.assertFalse(client.get(route).json["stopped"])


    def test_three_retries_then_review(self):
        job = {"attempts": 0, "state":"queued"}
        with patch.object(worker, "persist"), patch.object(
                worker, "evaluate", side_effect=worker.Retry("temporary")):
            for _ in range(3):
                worker.run_job(job, {}, {})
                self.assertEqual(job["state"], "waiting")
            worker.run_job(job, {}, {})
            self.assertEqual(job["state"], "review")
            self.assertEqual(job["attempts"], 4)
        job.update(state="waiting", attempts=6)
        with patch.object(worker, "persist"), patch("lite.score_worker.subprocess.Popen") as spawn:
            worker.supervise(job)
            spawn.assert_not_called()
            self.assertEqual(job["state"], "review")
