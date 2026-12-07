from __future__ import annotations

from typing import Callable

from ..config import Settings
from ..models import UploadResult, VideoItem

ProgressFn = Callable[[float], None]


class UploadError(Exception):
    """An upload failed with a message worth showing to the user."""


class Uploader:
    platform = ""

    def __init__(self, settings: Settings):
        self.settings = settings

    def upload(self, item: VideoItem, progress: ProgressFn) -> UploadResult:  # pragma: no cover
        raise NotImplementedError
