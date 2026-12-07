"""Checks a video against each platform's rules before uploading (uses ffprobe when installed)."""

from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .models import FACEBOOK_REELS, INSTAGRAM_REELS, VIDEO_EXTENSIONS, YOUTUBE


@dataclass
class VideoInfo:
    duration: float | None = None
    width: int | None = None
    height: int | None = None

    @property
    def vertical(self) -> bool | None:
        if not self.width or not self.height:
            return None
        return self.height > self.width


def probe(path: Path) -> VideoInfo:
    if not shutil.which("ffprobe"):
        return VideoInfo()
    try:
        out = subprocess.run(
            [
                "ffprobe", "-v", "error", "-select_streams", "v:0",
                "-show_entries", "stream=width,height:stream_side_data=rotation:format=duration",
                "-of", "json", str(path),
            ],
            capture_output=True, text=True, timeout=60, check=True,
        ).stdout
        data = json.loads(out)
    except (subprocess.SubprocessError, json.JSONDecodeError, OSError):
        return VideoInfo()
    stream = (data.get("streams") or [{}])[0]
    width, height = stream.get("width"), stream.get("height")
    rotation = 0
    for side in stream.get("side_data_list", []) or []:
        rotation = int(side.get("rotation", 0) or 0)
    if abs(rotation) in (90, 270) and width and height:
        width, height = height, width
    duration = data.get("format", {}).get("duration")
    return VideoInfo(float(duration) if duration else None, width, height)


def check(path: Path, platforms: list[str], info: VideoInfo | None = None) -> tuple[list[str], list[str]]:
    """Returns (errors, warnings). Errors stop the upload; warnings are only reported."""
    errors: list[str] = []
    warnings: list[str] = []
    if not path.exists():
        return [f"File not found: {path}"], []
    if path.suffix.lower() not in VIDEO_EXTENSIONS:
        warnings.append(f"{path.suffix} files may be rejected; MP4 (H.264 + AAC) is safest")

    info = info or probe(path)
    d, vertical = info.duration, info.vertical

    if YOUTUBE in platforms and d and d > 180:
        warnings.append(f"YouTube: {d:.0f}s is over 3 minutes, so it will post as a normal video, not a Short")
    if YOUTUBE in platforms and info.width and info.height and info.width > info.height:
        warnings.append("YouTube: landscape video will not be treated as a Short (use 9:16 or square)")
    if FACEBOOK_REELS in platforms and d and not 3 <= d <= 90:
        errors.append(f"Facebook Reels: must be 3-90 seconds, this is {d:.0f}s")
    if INSTAGRAM_REELS in platforms and d and not 3 <= d <= 900:
        errors.append(f"Instagram Reels: must be 3 seconds to 15 minutes, this is {d:.0f}s")
    if vertical is False and (FACEBOOK_REELS in platforms or INSTAGRAM_REELS in platforms):
        warnings.append("Reels: video is not vertical; 9:16 (e.g. 1080x1920) is recommended")
    return errors, warnings
