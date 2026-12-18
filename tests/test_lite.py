import json
import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from lite import cleanup, settings


class RetentionTests(unittest.TestCase):
    def test_anniversary(self):
        self.assertEqual(cleanup.expires(datetime(2024, 1, 31, 8)), datetime(2024, 2, 29, 8))
        self.assertEqual(cleanup.expires(datetime(2025, 12, 31)), datetime(2026, 1, 31))

    def test_cleanup_scope(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            audio = root / "recordings"
            folder = audio / "2026-01-31"
            folder.mkdir(parents=True)
            files = [folder / f"123_20260131_00000{i}.mp3" for i in range(3)]
            files.extend([files[0].with_suffix(".txt"), folder / "other.mp3"])
            for path in files:
                path.touch()
                old = datetime(2026, 1, 31, 12).timestamp()
                os.utime(path, (old, old))
            new = datetime(2026, 2, 26).timestamp()
            os.utime(files[2], (new, new))
            (root / "status.json").write_text(json.dumps(dict(file=str(files[1]), state="recording")))
            with patch.multiple(cleanup, ROOT=root, AUDIO=audio), patch.object(settings, "AUDIO", audio):
                cleanup.cleanup(datetime(2026, 2, 28, 12))
                self.assertTrue(files[0].exists())
                cleanup.cleanup(datetime(2026, 2, 28, 12, 1))
                self.assertFalse(files[0].exists())
                self.assertTrue(all(x.exists() for x in files[1:]))

    def test_config(self):
        config = dict(settings.DEFAULT, room="123")
        settings.validate(config)
        for invalid in [dict(interval=0), dict(pause=float("nan")), dict(room="../123"),
                        dict(bitrate=999), dict(unknown=True)]:
            with self.assertRaises(ValueError):
                settings.validate({**config, **invalid})
