"""Facebook Page videos, Facebook Reels and Instagram Reels through Meta's Graph API.

Flows used (all documented by Meta):

* Facebook Page video - chunked upload on graph-video.facebook.com/{page}/videos
  (upload_phase start -> transfer ... -> finish).
* Facebook Reels - /{page}/video_reels upload_phase=start, binary upload to
  rupload.facebook.com, then upload_phase=finish with video_state=PUBLISHED.
* Instagram Reels - /{ig-user}/media media_type=REELS upload_type=resumable,
  binary upload to rupload.facebook.com/ig-api-upload, wait for the container
  to reach FINISHED, then /{ig-user}/media_publish.
"""

from __future__ import annotations

import os
import time
from typing import Any, Callable

import requests

from ..config import Settings
from ..models import UploadResult, VideoItem
from .base import ProgressFn, Uploader, UploadError

GRAPH = "https://graph.facebook.com"
GRAPH_VIDEO = "https://graph-video.facebook.com"
RUPLOAD = "https://rupload.facebook.com"

TRANSIENT_HTTP = {429, 500, 502, 503, 504}
TRANSIENT_CODES = {1, 2, 4, 17, 341, 368, 32, 613}  # Meta "try again later" / rate-limit codes


class MetaError(UploadError):
    def __init__(self, message: str, *, code: int | None = None, transient: bool = False):
        super().__init__(message)
        self.code = code
        self.transient = transient


class GraphClient:
    """Thin wrapper over requests that raises readable errors and retries transient failures."""

    def __init__(self, token: str, version: str, session: requests.Session | None = None,
                 retries: int = 3, sleep: Callable[[float], None] = time.sleep):
        self.token = token
        self.version = version
        self.session = session or requests.Session()
        self.retries = retries
        self.sleep = sleep

    def url(self, path: str, host: str = GRAPH) -> str:
        if path.startswith("http"):
            return path
        return f"{host}/{self.version}/{path.lstrip('/')}"

    def request(self, method: str, url: str, *, retry: bool = True, timeout: float = 300,
                **kwargs: Any) -> dict[str, Any]:
        attempts = self.retries if retry else 1
        streams = self._streams(kwargs)
        positions = [s.tell() for s in streams]
        last: Exception | None = None
        for attempt in range(1, attempts + 1):
            try:
                resp = self.session.request(method, url, timeout=timeout, **kwargs)
                return self._parse(resp)
            except MetaError as exc:
                last = exc
                if not exc.transient or attempt == attempts:
                    raise
            except (requests.ConnectionError, requests.Timeout) as exc:
                last = exc
                if attempt == attempts:
                    raise UploadError(f"Network error: {exc}") from exc
            for stream, pos in zip(streams, positions):  # re-send file data from the start
                stream.seek(pos)
            self.sleep(min(2 ** attempt, 30))
        raise UploadError(str(last))

    @staticmethod
    def _streams(kwargs: dict[str, Any]) -> list[Any]:
        values = [kwargs.get("data"), *((kwargs.get("files") or {}).values())]
        found = []
        for value in values:
            fh = value[1] if isinstance(value, tuple) else value
            if hasattr(fh, "seek") and hasattr(fh, "tell"):
                found.append(fh)
        return found

    @staticmethod
    def _parse(resp: requests.Response) -> dict[str, Any]:
        try:
            body = resp.json()
        except ValueError:
            body = {"raw": resp.text[:500]}
        if resp.ok and not (isinstance(body, dict) and "error" in body):
            return body if isinstance(body, dict) else {"data": body}
        err = body.get("error", {}) if isinstance(body, dict) else {}
        if isinstance(err, str):
            err = {"message": err}
        code = err.get("code")
        msg = err.get("error_user_msg") or err.get("message") or body.get("raw") or resp.reason
        transient = resp.status_code in TRANSIENT_HTTP or code in TRANSIENT_CODES or bool(err.get("is_transient"))
        return_msg = f"HTTP {resp.status_code}: {msg}" + (f" (code {code})" if code else "")
        raise MetaError(return_msg, code=code, transient=transient)

    def get(self, path: str, **params: Any) -> dict[str, Any]:
        params.setdefault("access_token", self.token)
        return self.request("GET", self.url(path), params=params)

    def post(self, path: str, *, host: str = GRAPH, retry: bool = True, files: Any = None,
             **data: Any) -> dict[str, Any]:
        data.setdefault("access_token", self.token)
        data = {k: v for k, v in data.items() if v is not None}
        return self.request("POST", self.url(path, host), data=data, files=files, retry=retry)

    def rupload(self, upload_url: str, path: os.PathLike | str) -> dict[str, Any]:
        """Send the whole file to Meta's resumable upload host in one request."""
        size = os.path.getsize(path)
        with open(path, "rb") as fh:
            return self.request(
                "POST", upload_url,
                headers={"Authorization": f"OAuth {self.token}", "offset": "0", "file_size": str(size)},
                data=fh, timeout=1800,
            )


class _ChunkReader:
    """A file-like view of one byte range, so a chunk is streamed rather than read into memory."""

    def __init__(self, path: str, start: int, end: int):
        self.fh = open(path, "rb")
        self.end = end
        self.fh.seek(start)

    def read(self, n: int = -1) -> bytes:
        remaining = self.end - self.fh.tell()
        if remaining <= 0:
            return b""
        return self.fh.read(remaining if n < 0 else min(n, remaining))

    def seek(self, pos: int, whence: int = 0) -> int:
        return self.fh.seek(pos, whence)

    def tell(self) -> int:
        return self.fh.tell()

    def close(self) -> None:
        self.fh.close()


class _MetaUploader(Uploader):
    def __init__(self, settings: Settings, client: GraphClient | None = None,
                 sleep: Callable[[float], None] = time.sleep):
        super().__init__(settings)
        self.client = client or GraphClient(self.token(), settings.graph_version, sleep=sleep)
        self.sleep = sleep

    def token(self) -> str:
        return self.settings.fb_page_token


class FacebookVideoUploader(_MetaUploader):
    """A regular video post on a Facebook Page (chunked, works for files up to 10 GB)."""

    platform = "facebook"

    def upload(self, item: VideoItem, progress: ProgressFn) -> UploadResult:
        page = self.settings.fb_page_id
        size = item.path.stat().st_size
        start = self.client.post(f"{page}/videos", host=GRAPH_VIDEO, upload_phase="start", file_size=size)
        session_id = start["upload_session_id"]
        video_id = start.get("video_id")
        lo, hi = int(start["start_offset"]), int(start["end_offset"])

        while lo < hi:
            chunk = _ChunkReader(str(item.path), lo, hi)
            try:
                resp = self.client.post(
                    f"{page}/videos", host=GRAPH_VIDEO, upload_phase="transfer",
                    upload_session_id=session_id, start_offset=lo,
                    files={"video_file_chunk": ("chunk", chunk, "application/octet-stream")},
                )
            finally:
                chunk.close()
            lo, hi = int(resp["start_offset"]), int(resp["end_offset"])
            progress(min(lo / size, 1.0))

        finish: dict[str, Any] = {
            "upload_phase": "finish",
            "upload_session_id": session_id,
            "title": item.title[:255],
            "description": item.caption(),
        }
        if item.publish_at:
            finish.update(published="false", scheduled_publish_time=int(item.publish_at.timestamp()))
        elif item.privacy != "public":
            finish["published"] = "false"  # kept as an unpublished (draft) page video
        self.client.post(f"{page}/videos", host=GRAPH_VIDEO, retry=False, **finish)
        progress(1.0)
        note = "scheduled" if item.publish_at else ("saved unpublished" if item.privacy != "public" else None)
        return UploadResult(item.name, self.platform, True, post_id=video_id,
                            url=f"https://www.facebook.com/{page}/videos/{video_id}", note=note)


class FacebookReelsUploader(_MetaUploader):
    """A Reel on a Facebook Page (3-90 seconds, vertical)."""

    platform = "facebook_reels"

    def upload(self, item: VideoItem, progress: ProgressFn) -> UploadResult:
        page = self.settings.fb_page_id
        start = self.client.post(f"{page}/video_reels", upload_phase="start")
        video_id = start["video_id"]
        upload_url = start.get("upload_url") or f"{RUPLOAD}/video-upload/{self.settings.graph_version}/{video_id}"
        self.client.rupload(upload_url, item.path)
        progress(0.8)

        finish: dict[str, Any] = {"upload_phase": "finish", "video_id": video_id,
                                  "description": item.caption(), "title": item.title[:255]}
        if item.publish_at:
            finish.update(video_state="SCHEDULED", scheduled_publish_time=int(item.publish_at.timestamp()))
        elif item.privacy != "public":
            finish["video_state"] = "DRAFT"
        else:
            finish["video_state"] = "PUBLISHED"
        resp = self.client.post(f"{page}/video_reels", retry=False, **finish)
        if resp.get("success") is False:
            raise UploadError(f"Facebook did not accept the Reel: {resp}")

        note = self._wait(video_id)
        progress(1.0)
        return UploadResult(item.name, self.platform, True, post_id=video_id,
                            url=f"https://www.facebook.com/reel/{video_id}", note=note)

    def _wait(self, video_id: str) -> str | None:
        """Poll until Facebook has processed the Reel; only a reported error fails the upload."""
        deadline = time.monotonic() + self.settings.processing_timeout
        while time.monotonic() < deadline:
            status = self.client.get(video_id, fields="status").get("status", {})
            video_status = status.get("video_status")
            phases = [status.get(p, {}) or {} for p in ("uploading_phase", "processing_phase", "publishing_phase")]
            for phase in phases:
                if phase.get("status") == "error":
                    errors = phase.get("errors") or phase
                    raise UploadError(f"Facebook rejected the Reel: {errors}")
            if video_status == "error":
                raise UploadError(f"Facebook rejected the Reel: {status}")
            if video_status == "ready" or phases[-1].get("status") == "complete":
                return None
            self.sleep(10)
        return "still processing on Facebook; check the Page in a few minutes"


class InstagramReelsUploader(_MetaUploader):
    """A Reel on an Instagram professional (business or creator) account."""

    platform = "instagram_reels"

    def token(self) -> str:
        return self.settings.instagram_token

    def upload(self, item: VideoItem, progress: ProgressFn) -> UploadResult:
        ig = self.settings.ig_user_id
        note = None
        if item.publish_at:
            note = "Instagram's API cannot schedule posts, so this was published now"
        container = self.client.post(
            f"{ig}/media", media_type="REELS", upload_type="resumable",
            caption=item.caption()[:2200], share_to_feed="true",
        )
        container_id = container["id"]
        upload_url = container.get("uri") or f"{RUPLOAD}/ig-api-upload/{self.settings.graph_version}/{container_id}"
        self.client.rupload(upload_url, item.path)
        progress(0.6)

        self._wait(container_id)
        progress(0.9)
        published = self.client.post(f"{ig}/media_publish", creation_id=container_id, retry=False)
        media_id = published["id"]
        url = None
        try:
            url = self.client.get(media_id, fields="permalink").get("permalink")
        except UploadError:
            pass
        progress(1.0)
        return UploadResult(item.name, self.platform, True, post_id=media_id, url=url, note=note)

    def _wait(self, container_id: str) -> None:
        deadline = time.monotonic() + self.settings.processing_timeout
        while time.monotonic() < deadline:
            info = self.client.get(container_id, fields="status_code,status")
            code = info.get("status_code")
            if code == "FINISHED":
                return
            if code in ("ERROR", "EXPIRED"):
                raise UploadError(f"Instagram could not process the video: {info.get('status') or code}")
            self.sleep(5)
        raise UploadError("Instagram took too long to process the video (raise PROCESSING_TIMEOUT)")
