import json
import subprocess
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from social_uploader import media
from social_uploader.config import Settings
from social_uploader.manifest import item_from_dict, items_from_paths, load_manifest
from social_uploader.models import PLATFORMS, VideoItem, parse_platforms
from social_uploader.platforms.base import UploadError
from social_uploader.platforms.meta import (
    FacebookReelsUploader, FacebookVideoUploader, GraphClient, InstagramReelsUploader, MetaError,
)
from social_uploader.platforms.youtube import shorts_title
from social_uploader.runner import run


class FakeResponse:
    def __init__(self, body, status=200):
        self.body, self.status_code = body, status
        self.ok = status < 400
        self.reason = "error"
        self.text = json.dumps(body)

    def json(self):
        return self.body


class FakeSession:
    """Answers requests from a list of (matcher, body[, status]) in order and records each call."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    def request(self, method, url, **kwargs):
        data = kwargs.get("data")
        if hasattr(data, "read"):
            kwargs["body_bytes"] = data.read()
        for key, (_, fh, _) in (kwargs.get("files") or {}).items():
            kwargs.setdefault("chunks", []).append(fh.read())
        self.calls.append((method, url, kwargs))
        if not self.replies:
            raise AssertionError(f"unexpected request {method} {url}")
        expect, body, *status = self.replies.pop(0)
        assert expect in url, f"expected '{expect}' in {url}"
        return FakeResponse(body, *(status or [200]))


SETTINGS = Settings(fb_page_id="111", fb_page_token="PAGE", ig_user_id="222", processing_timeout=5)


def video(tmp: Path, name="clip.mp4", size=1000) -> Path:
    p = tmp / name
    p.write_bytes(bytes(range(256)) * (size // 256) + b"x" * (size % 256))
    return p


class ModelTests(unittest.TestCase):
    def test_platform_aliases(self):
        self.assertEqual(parse_platforms("all"), list(PLATFORMS))
        self.assertEqual(parse_platforms("yt; ig;facebook-shorts"), ["youtube", "instagram_reels", "facebook_reels"])
        with self.assertRaises(ValueError):
            parse_platforms("tiktok")

    def test_caption_and_shorts_title(self):
        item = VideoItem(Path("a.mp4"), "Title", "More text", ["tech tips", "#wifi"])
        item.tags = ["techtips", "wifi"]
        self.assertEqual(item.caption(), "Title\n\nMore text\n\n#techtips #wifi")
        self.assertEqual(shorts_title("Hello"), "Hello #Shorts")
        self.assertEqual(shorts_title("Hi #shorts"), "Hi #shorts")
        self.assertEqual(shorts_title("x" * 99), "x" * 99)


class ManifestTests(unittest.TestCase):
    def test_csv_folder_and_sidecar(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            video(tmp, "my_first-clip.mp4")
            video(tmp, "second.mp4")
            (tmp / "second.json").write_text(json.dumps({"title": "From sidecar", "tags": ["a", "b"]}))
            (tmp / "list.csv").write_text(
                "file,title,platforms,privacy,publish_at\n"
                "my_first-clip.mp4,,yt;ig,unlisted,\n"
                "second.mp4,,all,public,2026-12-20T18:00:00Z\n")
            items = load_manifest(tmp / "list.csv")
            self.assertEqual(items[0].title, "My first clip")
            self.assertEqual(items[0].platforms, ["youtube", "instagram_reels"])
            self.assertEqual(items[0].privacy, "unlisted")
            self.assertEqual(items[1].title, "From sidecar")
            self.assertEqual(items[1].tags, ["a", "b"])
            self.assertEqual(items[1].publish_at, datetime(2026, 12, 20, 18, tzinfo=timezone.utc))
            self.assertEqual(len(items_from_paths([tmp], {"platforms": "fb"})), 2)

    def test_bad_values(self):
        with self.assertRaises(ValueError):
            item_from_dict({"file": "a.mp4", "privacy": "secret"}, Path("."))
        with self.assertRaises(ValueError):
            item_from_dict({"file": "a.mp4", "publish_at": "2026-12-20T18:00:00"}, Path("."))


class MetaTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def uploader(self, cls, replies):
        session = FakeSession(replies)
        client = GraphClient("PAGE", "v24.0", session=session, sleep=lambda s: None)
        return cls(SETTINGS, client=client, sleep=lambda s: None), session

    def test_instagram_reel(self):
        path = video(self.tmp, size=700)
        up, s = self.uploader(InstagramReelsUploader, [
            ("/222/media", {"id": "C1", "uri": "https://rupload.facebook.com/ig-api-upload/v24.0/C1"}),
            ("rupload.facebook.com/ig-api-upload", {"success": True}),
            ("/C1", {"status_code": "IN_PROGRESS"}),
            ("/C1", {"status_code": "FINISHED"}),
            ("/222/media_publish", {"id": "M9"}),
            ("/M9", {"permalink": "https://www.instagram.com/reel/abc/"}),
        ])
        item = VideoItem(path, "Hello", tags=["tech"])
        result = up.upload(item, lambda f: None)
        self.assertTrue(result.ok)
        self.assertEqual(result.url, "https://www.instagram.com/reel/abc/")
        create = s.calls[0][2]["data"]
        self.assertEqual((create["media_type"], create["upload_type"]), ("REELS", "resumable"))
        self.assertEqual(create["caption"], "Hello\n\n#tech")
        upload = s.calls[1][2]
        self.assertEqual(upload["headers"]["Authorization"], "OAuth PAGE")
        self.assertEqual(upload["headers"]["file_size"], "700")
        self.assertEqual(upload["body_bytes"], path.read_bytes())
        self.assertEqual(s.calls[4][2]["data"]["creation_id"], "C1")

    def test_instagram_processing_error(self):
        path = video(self.tmp)
        up, _ = self.uploader(InstagramReelsUploader, [
            ("/222/media", {"id": "C1"}),
            ("ig-api-upload/v24.0/C1", {"success": True}),
            ("/C1", {"status_code": "ERROR", "status": "Error: unsupported codec"}),
        ])
        with self.assertRaisesRegex(UploadError, "unsupported codec"):
            up.upload(VideoItem(path, "x"), lambda f: None)

    def test_facebook_reel(self):
        path = video(self.tmp)
        up, s = self.uploader(FacebookReelsUploader, [
            ("/111/video_reels", {"video_id": "V1", "upload_url": "https://rupload.facebook.com/video-upload/v24.0/V1"}),
            ("rupload.facebook.com/video-upload", {"success": True}),
            ("/111/video_reels", {"success": True}),
            ("/V1", {"status": {"video_status": "processing", "processing_phase": {"status": "in_progress"}}}),
            ("/V1", {"status": {"video_status": "ready"}}),
        ])
        result = up.upload(VideoItem(path, "Reel title"), lambda f: None)
        self.assertTrue(result.ok)
        self.assertEqual(result.url, "https://www.facebook.com/reel/V1")
        finish = s.calls[2][2]["data"]
        self.assertEqual((finish["upload_phase"], finish["video_state"]), ("finish", "PUBLISHED"))

    def test_facebook_reel_scheduled(self):
        path = video(self.tmp)
        up, s = self.uploader(FacebookReelsUploader, [
            ("/111/video_reels", {"video_id": "V1"}),
            ("video-upload/v24.0/V1", {"success": True}),
            ("/111/video_reels", {"success": True}),
            ("/V1", {"status": {"video_status": "ready"}}),
        ])
        when = datetime(2026, 12, 20, 18, tzinfo=timezone.utc)
        up.upload(VideoItem(path, "t", publish_at=when), lambda f: None)
        finish = s.calls[2][2]["data"]
        self.assertEqual(finish["video_state"], "SCHEDULED")
        self.assertEqual(finish["scheduled_publish_time"], int(when.timestamp()))

    def test_facebook_chunked_video(self):
        path = video(self.tmp, size=1000)
        up, s = self.uploader(FacebookVideoUploader, [
            ("graph-video.facebook.com/v24.0/111/videos", {"upload_session_id": "S", "video_id": "V2", "start_offset": "0", "end_offset": "600"}),
            ("/111/videos", {"start_offset": "600", "end_offset": "1000"}),
            ("/111/videos", {"start_offset": "1000", "end_offset": "1000"}),
            ("/111/videos", {"success": True}),
        ])
        progress = []
        result = up.upload(VideoItem(path, "Title", "Desc"), progress.append)
        self.assertTrue(result.ok)
        self.assertEqual(result.post_id, "V2")
        sent = s.calls[1][2]["chunks"][0] + s.calls[2][2]["chunks"][0]
        self.assertEqual(sent, path.read_bytes())
        self.assertEqual(s.calls[3][2]["data"]["upload_phase"], "finish")
        self.assertEqual(progress[-1], 1.0)

    def test_transient_error_retried_and_permanent_error_raised(self):
        session = FakeSession([
            ("/x", {"error": {"message": "busy", "code": 2}}, 500),
            ("/x", {"ok": True}),
            ("/y", {"error": {"message": "Invalid OAuth access token", "code": 190}}, 400),
        ])
        client = GraphClient("T", "v24.0", session=session, sleep=lambda s: None)
        self.assertEqual(client.get("x"), {"ok": True})
        with self.assertRaisesRegex(MetaError, "Invalid OAuth"):
            client.get("y")
        self.assertEqual(len(session.calls), 3)

    def test_publish_is_not_retried(self):
        session = FakeSession([("/p", {"error": {"message": "busy", "code": 2}}, 500)])
        client = GraphClient("T", "v24.0", session=session, sleep=lambda s: None)
        with self.assertRaises(MetaError):
            client.post("p", retry=False)
        self.assertEqual(len(session.calls), 1)


class YouTubeTests(unittest.TestCase):
    def test_upload_body_and_schedule(self):
        from social_uploader.platforms import youtube

        with tempfile.TemporaryDirectory() as d:
            path = video(Path(d))
            service = mock.MagicMock()
            request = service.videos.return_value.insert.return_value
            request.next_chunk.side_effect = [(mock.Mock(progress=lambda: 0.5), None), (None, {"id": "abc"})]
            when = datetime(2026, 12, 20, 18, tzinfo=timezone.utc)
            item = VideoItem(path, "My short", "Desc", ["tech"], publish_at=when)
            with mock.patch.object(youtube, "build_service", return_value=service):
                progress = []
                result = youtube.YouTubeUploader(SETTINGS).upload(item, progress.append)
            self.assertEqual(result.url, "https://youtube.com/shorts/abc")
            body = service.videos.return_value.insert.call_args.kwargs["body"]
            self.assertEqual(body["snippet"]["title"], "My short #Shorts")
            self.assertEqual(body["snippet"]["description"], "Desc\n\n#tech")
            self.assertEqual(body["status"]["privacyStatus"], "private")
            self.assertEqual(body["status"]["publishAt"], when.isoformat())
            self.assertEqual(progress, [0.5, 1.0])


class RunnerTests(unittest.TestCase):
    def test_run_in_parallel_with_failures_and_missing_settings(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            items = [VideoItem(video(tmp, f"v{i}.mp4"), f"V{i}") for i in range(3)]
            items.append(VideoItem(tmp / "missing.mp4", "gone", platforms=["facebook"]))
            settings = Settings(fb_page_id="1", fb_page_token="t", yt_client_secrets=str(tmp / "cs.json"),
                                yt_token_file=str(tmp / "tok.json"))

            class Ok:
                def __init__(self, platform):
                    self.platform = platform

                def upload(self, item, progress):
                    progress(0.5)
                    if item.name == "v1.mp4" and self.platform == "facebook":
                        raise UploadError("boom")
                    from social_uploader.models import UploadResult
                    return UploadResult(item.name, self.platform, True, post_id="id")

            with mock.patch("social_uploader.runner.make_uploader", lambda p, s: Ok(p)), \
                 mock.patch("social_uploader.media.probe", return_value=media.VideoInfo()):
                results = run(items, settings, log=lambda m: None, workers=4)

            by = {(r.video, r.platform): r for r in results}
            self.assertEqual(len(results), 13)
            self.assertTrue(by[("v0.mp4", "facebook")].ok)
            self.assertTrue(by[("v2.mp4", "facebook_reels")].ok)
            self.assertEqual(by[("v1.mp4", "facebook")].error, "boom")
            self.assertIn("IG_USER_ID", by[("v0.mp4", "instagram_reels")].error)
            self.assertIn("YT_CLIENT_SECRETS", by[("v0.mp4", "youtube")].error)
            self.assertIn("File not found", by[("missing.mp4", "facebook")].error)

    def test_media_checks(self):
        with tempfile.TemporaryDirectory() as d:
            p = video(Path(d))
            errors, warnings = media.check(p, list(PLATFORMS), media.VideoInfo(120, 1920, 1080))
            self.assertTrue(any(e.startswith("Facebook Reels") for e in errors))
            self.assertTrue(any("landscape" in w for w in warnings))
            errors, warnings = media.check(p, list(PLATFORMS), media.VideoInfo(30, 1080, 1920))
            self.assertEqual((errors, warnings), ([], []))

    @unittest.skipUnless(__import__("shutil").which("ffmpeg"), "ffmpeg not installed")
    def test_probe_real_file(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "v.mp4"
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=blue:s=108x192:d=4",
                            "-pix_fmt", "yuv420p", str(out)], check=True)
            info = media.probe(out)
            self.assertEqual((info.width, info.height), (108, 192))
            self.assertAlmostEqual(info.duration, 4, delta=0.2)
            self.assertTrue(info.vertical)


if __name__ == "__main__":
    unittest.main()
