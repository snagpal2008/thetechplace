from __future__ import annotations

from ..config import Settings
from ..models import FACEBOOK, FACEBOOK_REELS, INSTAGRAM_REELS, YOUTUBE
from .base import ProgressFn, Uploader, UploadError
from .meta import FacebookReelsUploader, FacebookVideoUploader, InstagramReelsUploader
from .youtube import YouTubeUploader

UPLOADERS: dict[str, type[Uploader]] = {
    YOUTUBE: YouTubeUploader,
    FACEBOOK: FacebookVideoUploader,
    FACEBOOK_REELS: FacebookReelsUploader,
    INSTAGRAM_REELS: InstagramReelsUploader,
}


def make_uploader(platform: str, settings: Settings) -> Uploader:
    return UPLOADERS[platform](settings)


__all__ = ["UPLOADERS", "make_uploader", "Uploader", "UploadError", "ProgressFn"]
