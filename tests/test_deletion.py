import importlib.util
import json
import os
import secrets
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from lite import deletion, settings


class DeletionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.audio = self.root / "recordings"
        self.stem = "123_20240101_123456"
        for target, kwargs in ((settings, dict(AUDIO=self.audio)),
                               (deletion, dict(ROOT=self.root, AUDIO=self.audio))):
            mock = patch.multiple(target, **kwargs)
            mock.start()
            self.addCleanup(mock.stop)
        directory = settings.folder(self.stem)
        directory.mkdir(parents=True)
        self.paths = {ext: directory / f"{self.stem}.{ext}" for ext in deletion.SUFFIXES}
        for path in self.paths.values():
            path.write_text("{}")

    def test_scope(self):
        other = self.paths["mp3"].with_name("123_20240101_123457.mp3")
        other.touch()
        self.assertEqual(deletion.remove_record("../" + self.stem), 400)
        self.assertEqual(deletion.remove_record(self.stem), 204)
        self.assertFalse(any(p.exists() for p in self.paths.values()))
        self.assertTrue(other.exists())
        self.assertEqual(deletion.remove_record(self.stem), 404)

    def test_active_or_unfinished(self):
        status = self.root / "status.json"
        status.write_text(json.dumps(dict(state="recording", file=str(self.paths["mp3"]))))
        self.assertEqual(deletion.remove_record(self.stem), 409)
        status.write_text("{}")
        self.paths["summary.json"].unlink()
        self.assertEqual(deletion.remove_record(self.stem), 409)
        self.assertTrue(self.paths["mp3"].exists())

    def test_expired_audio(self):
        self.paths["mp3"].unlink()
        self.assertEqual(deletion.remove_record(self.stem), 204)

    @unittest.skipIf(os.name == "nt", "requires POSIX symlinks")
    def test_symlink(self):
        self.paths["txt"].unlink()
        self.paths["txt"].symlink_to(self.paths["mp3"])
        self.assertEqual(deletion.remove_record(self.stem), 409)
        self.assertTrue(self.paths["mp3"].exists())

    @unittest.skipUnless(importlib.util.find_spec("flask"), "requires lite dependencies")
    def test_confirmation(self):
        with patch.dict(os.environ, SECRET_KEY=secrets.token_hex(), LOGIN_HASH="unused"):
            from lite import web
        client = web.app.test_client()
        endpoint = "/records/" + self.stem + "/delete"
        payload = {"confirm": self.stem}
        self.assertEqual(client.post(endpoint, json=payload).status_code, 401)
        with client.session_transaction() as session:
            session["csrf"] = "csrf"
        headers = {"X-CSRF": "csrf"}
        with patch.object(web, "request_delete", side_effect=deletion.remove_record):
            self.assertEqual(client.post(endpoint, json=payload).status_code, 403)
            self.assertEqual(client.post(endpoint, headers=headers, json={}).status_code, 400)
            self.assertEqual(client.post(endpoint, headers=headers, json=payload).status_code, 204)
