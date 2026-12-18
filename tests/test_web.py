import hashlib
import importlib.util
import os
import secrets
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


@unittest.skipUnless(importlib.util.find_spec("flask"), "requires lite/requirements.txt")
class WebTests(unittest.TestCase):
    def test_transcript_only(self):
        key = secrets.token_hex(24)
        with patch.dict(os.environ, SECRET_KEY=secrets.token_hex(32),
                        LOGIN_HASH=hashlib.sha256(key.encode()).hexdigest()):
            from lite import web
        with tempfile.TemporaryDirectory() as tmp, patch.object(web, "folder", return_value=Path(tmp)):
            stem = "123_20261218_123456"
            url = "/file/" + stem + "/"
            Path(tmp, stem + ".mp3").write_bytes(b"audio")
            Path(tmp, stem + ".txt").write_text(
                "[12:34:56] 你好。\n[12:34:57] （停顿2.34秒）\n", encoding="utf8")
            client = web.app.test_client()
            self.assertEqual(client.get(url + "txt").status_code, 401)
            with patch.object(web, "HASH", hashlib.sha256(key.encode()).hexdigest()):
                self.assertEqual(client.post("/login", data={"key": key}).status_code, 303)
            self.assertEqual(client.post("/settings", json={}).status_code, 403)
            self.assertEqual(client.get(url + "mp3").status_code, 404)
            self.assertEqual(client.get(url + "mp3?download").status_code, 404)
            result = client.get(url + "txt")
            self.assertIn("_transcript.txt", result.headers["Content-Disposition"])
            self.assertEqual(result.data.decode().splitlines(), ["[12:34:56] 你好。", "（停顿2.3秒）"])
