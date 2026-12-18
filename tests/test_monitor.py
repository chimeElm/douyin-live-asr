import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import av
import httpx

from douyin_asr.monitor import Monitor
from douyin_asr.stream.fetcher import DouyinFetcher, DouyinFetchError, StreamInfo
from douyin_asr.transcriber import Transcriber

ROOM = "https://live.douyin.com/123"


class MonitorTests(unittest.TestCase):
    def test_anonymous_session(self):
        pages = []
        replies = [4, 4, None, 4]

        def handle(request):
            if request.url.path.startswith("/webcast/"):
                self.assertEqual(request.headers["cookie"], "ttwid=guest")
                status = replies.pop(0)
                if status is None:
                    return httpx.Response(200, content=b"")
                return httpx.Response(200, json={"data": {"data": [{"status": status}]}})
            self.assertNotIn("cookie", request.headers)
            pages.append(request.url)
            return httpx.Response(200, headers={"Set-Cookie": "ttwid=guest; Path=/"})

        client = httpx.Client
        with patch("douyin_asr.stream.fetcher.httpx.Client",
                   side_effect=lambda **kw: client(transport=httpx.MockTransport(handle), **kw)):
            fetcher = DouyinFetcher()
            self.assertFalse(fetcher.fetch(ROOM).is_live)
            self.assertFalse(fetcher.fetch(ROOM).is_live)
            with self.assertRaises(DouyinFetchError):
                fetcher.fetch(ROOM)
            self.assertFalse(fetcher.fetch(ROOM).is_live)
            fetcher.close()
        self.assertEqual(len(pages), 2)

    @patch("douyin_asr.monitor.MIN_DETECT_INTERVAL", 0)
    @patch("douyin_asr.monitor.AudioCapture")
    @patch("douyin_asr.monitor.DouyinFetcher")
    @patch("douyin_asr.monitor.Transcriber")
    def test_reconnect(self, model, fetcher, capture):
        live = StreamInfo(is_live=True, flv_url="stream", anchor_name="demo")
        fetcher.return_value.fetch.side_effect = [
            StreamInfo(), DouyinFetchError("offline"), live, live, StreamInfo()
        ]
        capture.return_value.read_chunk.side_effect = [bytes(19200), None] * 2
        asr = model.return_value
        asr.feed.return_value = "识别"
        asr.flush.return_value = "完成"
        asr.has_punc = False
        with tempfile.TemporaryDirectory() as directory:
            events = []
            def publish(event, *args):
                events.append((event, *args))
                if event == "log" and "直播结束" in args[1]:
                    monitor.request_stop()

            monitor = Monitor(dict(live_url=ROOM, save_dir=directory, background_asr=True), publish)
            monitor._stop.wait = Mock()
            monitor.run()
            self.assertFalse(any(e[0] == "error" for e in events))
            fetcher.return_value.close.assert_called_once()
            files = sorted(Path(directory).glob("*.mp3"))
            self.assertEqual(len(files), 2)
            for file in files:
                with av.open(str(file)) as audio:
                    self.assertGreater(sum(x.samples for x in audio.decode(audio=0)), 0)
            transcript, = Path(directory).glob("*.txt")
            self.assertEqual(transcript.read_text(encoding="utf8").count("识别完成"), 2)

    def test_final_chunk_resets_cache(self):
        t = Transcriber()
        t._model = Mock()
        t._model.generate.return_value = [{"text": "末尾"}]
        t._cache = {"state": 1}
        self.assertEqual(t.flush(), "末尾")
        self.assertEqual(t._cache, {})

    @patch("douyin_asr.monitor.Transcriber.load", side_effect=RuntimeError("no model"))
    def test_record_if_model_fails(self, load):
        with tempfile.TemporaryDirectory() as directory:
            m = Monitor(dict(live_url=ROOM, save_dir=directory, background_asr=True), Mock())
            with patch("douyin_asr.monitor.DouyinFetcher") as fetcher, \
                    patch("douyin_asr.monitor.AudioCapture") as capture:
                fetcher.return_value.fetch.return_value = StreamInfo(is_live=True, flv_url="test")
                def read():
                    m.request_stop()
                    return bytes(19200)
                capture.return_value.read_chunk.side_effect = read
                m.run()
            self.assertTrue(list(Path(directory).glob("*.mp3")))
            self.assertFalse(list(Path(directory).glob("*.txt")))


if __name__ == "__main__":
    unittest.main()
