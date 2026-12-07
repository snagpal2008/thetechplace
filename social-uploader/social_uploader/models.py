"""Data types shared by every part of the app."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

YOUTUBE = "youtube"
FACEBOOK = "facebook"
FACEBOOK_REELS = "facebook_reels"
INSTAGRAM_REELS = "instagram_reels"

PLATFORMS = (YOUTUBE, FACEBOOK, FACEBOOK_REELS, INSTAGRAM_REELS)

# Friendly names people may type in a CSV or on the command line.
ALIASES = {
    "yt": YOUTUBE,
    "youtube_shorts": YOUTUBE,
    "shorts": YOUTUBE,
    "fb": FACEBOOK,
    "facebook_video": FACEBOOK,
    "fb_reels": FACEBOOK_REELS,
    "facebook_shorts": FACEBOOK_REELS,
    "fb_shorts": FACEBOOK_REELS,
    "ig": INSTAGRAM_REELS,
    "instagram": INSTAGRAM_REELS,
    "reels": INSTAGRAM_REELS,
    "ig_reels": INSTAGRAM_REELS,
}

VIDEO_EXTENSIONS = {".mp4", ".mov", ".m4v"}
PRIVACY_VALUES = ("public", "unlisted", "private")


def parse_platforms(value: str | list[str] | None) -> list[str]:
    """Turn 'all', 'yt;ig', ['youtube', 'fb'] ... into a list of canonical platform names."""
    if value is None or value == "" or value == []:
        return list(PLATFORMS)
    parts = value if isinstance(value, list) else str(value).replace(";", ",").replace("|", ",").split(",")
    result: list[str] = []
    for raw in parts:
        name = raw.strip().lower().replace("-", "_").replace(" ", "_")
        if not name:
            continue
        if name == "all":
            return list(PLATFORMS)
        name = ALIASES.get(name, name)
        if name not in PLATFORMS:
            raise ValueError(f"Unknown platform '{raw.strip()}'. Use: all, {', '.join(PLATFORMS)}")
        if name not in result:
            result.append(name)
    return result or list(PLATFORMS)


def parse_tags(value: str | list[str] | None) -> list[str]:
    if not value:
        return []
    parts = value if isinstance(value, list) else str(value).replace(";", ",").split(",")
    return [t.strip().lstrip("#") for t in parts if t.strip().lstrip("#")]


@dataclass
class VideoItem:
    """One video file plus the text that goes with it."""

    path: Path
    title: str
    description: str = ""
    tags: list[str] = field(default_factory=list)
    platforms: list[str] = field(default_factory=lambda: list(PLATFORMS))
    privacy: str = "public"
    publish_at: datetime | None = None
    youtube_category: str = "22"  # People & Blogs
    made_for_kids: bool = False

    @property
    def name(self) -> str:
        return self.path.name

    def hashtags(self) -> str:
        return " ".join(f"#{t.replace(' ', '')}" for t in self.tags)

    def caption(self) -> str:
        """Caption for Instagram / Facebook Reels: title, description, hashtags."""
        parts = [self.title.strip()]
        if self.description.strip() and self.description.strip() != self.title.strip():
            parts.append(self.description.strip())
        if self.tags:
            parts.append(self.hashtags())
        return "\n\n".join(p for p in parts if p)


@dataclass
class UploadResult:
    video: str
    platform: str
    ok: bool
    post_id: str | None = None
    url: str | None = None
    error: str | None = None
    note: str | None = None
    seconds: float = 0.0
