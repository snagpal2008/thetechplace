"""YouTube Shorts through the YouTube Data API v3 (videos.insert, resumable upload).

YouTube has no separate Shorts endpoint: a vertical or square video up to
3 minutes long is shown as a Short. Adding #Shorts to the title helps.
"""

from __future__ import annotations

import threading
from pathlib import Path

from ..config import Settings
from ..models import UploadResult, VideoItem
from .base import ProgressFn, Uploader, UploadError

SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.readonly",
]

_auth_lock = threading.Lock()


def get_credentials(settings: Settings, interactive: bool = True):
    """Load the saved token, refreshing it; run the browser sign-in once if there is none."""
    try:
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow
    except ImportError as exc:
        raise UploadError("Install the Google libraries: pip install -r requirements.txt") from exc

    with _auth_lock:
        token_path = Path(settings.yt_token_file)
        creds = None
        if token_path.exists():
            creds = Credentials.from_authorized_user_file(str(token_path), SCOPES)
        if creds and creds.valid:
            return creds
        if creds and creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
                token_path.write_text(creds.to_json())
                return creds
            except Exception:  # refresh token revoked or expired: sign in again
                creds = None
        if not interactive:
            raise UploadError("YouTube is not signed in. Run: python -m social_uploader auth youtube")
        secrets = Path(settings.yt_client_secrets)
        if not secrets.exists():
            raise UploadError(f"YouTube OAuth client file not found: {secrets}")
        flow = InstalledAppFlow.from_client_secrets_file(str(secrets), SCOPES)
        creds = flow.run_local_server(port=0, prompt="consent", open_browser=True)
        token_path.write_text(creds.to_json())
        return creds


def build_service(settings: Settings, interactive: bool = False):
    from googleapiclient.discovery import build

    return build("youtube", "v3", credentials=get_credentials(settings, interactive), cache_discovery=False)


def shorts_title(title: str) -> str:
    title = title.strip()[:100] or "Short"
    if "#shorts" in title.lower():
        return title
    tagged = f"{title} #Shorts"
    return tagged if len(tagged) <= 100 else title


class YouTubeUploader(Uploader):
    platform = "youtube"
    chunk_size = 8 * 1024 * 1024

    def upload(self, item: VideoItem, progress: ProgressFn) -> UploadResult:
        from googleapiclient.errors import HttpError
        from googleapiclient.http import MediaFileUpload

        service = build_service(self.settings)  # one per job: the client is not thread-safe
        status: dict = {"privacyStatus": item.privacy, "selfDeclaredMadeForKids": item.made_for_kids}
        note = None
        if item.publish_at:
            status.update(privacyStatus="private", publishAt=item.publish_at.isoformat())
            note = f"scheduled for {item.publish_at.isoformat()}"
        description = item.description
        if item.tags:
            description = f"{description}\n\n{item.hashtags()}".strip()
        body = {
            "snippet": {
                "title": shorts_title(item.title),
                "description": description[:5000],
                "tags": item.tags,
                "categoryId": item.youtube_category,
            },
            "status": status,
        }
        media = MediaFileUpload(str(item.path), chunksize=self.chunk_size, resumable=True)
        request = service.videos().insert(part="snippet,status", body=body, media_body=media)
        response = None
        try:
            while response is None:
                chunk_status, response = request.next_chunk(num_retries=5)
                if chunk_status:
                    progress(chunk_status.progress())
        except HttpError as exc:
            raise UploadError(f"YouTube: {_http_error_message(exc)}") from exc
        video_id = response["id"]
        progress(1.0)
        return UploadResult(item.name, self.platform, True, post_id=video_id,
                            url=f"https://youtube.com/shorts/{video_id}", note=note)


def _http_error_message(exc) -> str:
    try:
        import json

        err = json.loads(exc.content.decode())["error"]
        reason = (err.get("errors") or [{}])[0].get("reason", "")
        msg = err.get("message", str(exc))
        if reason == "quotaExceeded":
            msg += " (the daily upload quota is used up; it resets at midnight Pacific time)"
        if reason == "uploadLimitExceeded":
            msg += " (the channel's daily upload limit was reached)"
        return msg
    except Exception:
        return str(exc)
