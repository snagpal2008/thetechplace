"""Settings, read from environment variables and an optional .env file."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

try:
    from dotenv import load_dotenv
except ImportError:  # python-dotenv is optional
    load_dotenv = None


@dataclass
class Settings:
    graph_version: str = "v24.0"
    fb_page_id: str = ""
    fb_page_token: str = ""
    ig_user_id: str = ""
    ig_token: str = ""
    yt_client_secrets: str = "client_secret.json"
    yt_token_file: str = "youtube_token.json"
    max_workers: int = 4
    processing_timeout: int = 900
    log_dir: str = "upload-logs"

    @property
    def instagram_token(self) -> str:
        return self.ig_token or self.fb_page_token

    def missing_for(self, platform: str) -> list[str]:
        """Names of settings a platform needs but that are empty."""
        from .models import FACEBOOK, FACEBOOK_REELS, INSTAGRAM_REELS, YOUTUBE

        missing: list[str] = []
        if platform in (FACEBOOK, FACEBOOK_REELS):
            if not self.fb_page_id:
                missing.append("FB_PAGE_ID")
            if not self.fb_page_token:
                missing.append("FB_PAGE_TOKEN")
        elif platform == INSTAGRAM_REELS:
            if not self.ig_user_id:
                missing.append("IG_USER_ID")
            if not self.instagram_token:
                missing.append("IG_TOKEN or FB_PAGE_TOKEN")
        elif platform == YOUTUBE:
            if not Path(self.yt_token_file).exists() and not Path(self.yt_client_secrets).exists():
                missing.append(f"YT_CLIENT_SECRETS file ({self.yt_client_secrets})")
        return missing


def load_settings(env_file: str | None = ".env") -> Settings:
    if load_dotenv and env_file and Path(env_file).exists():
        load_dotenv(env_file, override=False)
    env = os.environ.get
    return Settings(
        graph_version=env("META_GRAPH_VERSION", "v24.0") or "v24.0",
        fb_page_id=env("FB_PAGE_ID", ""),
        fb_page_token=env("FB_PAGE_TOKEN", ""),
        ig_user_id=env("IG_USER_ID", ""),
        ig_token=env("IG_TOKEN", ""),
        yt_client_secrets=env("YT_CLIENT_SECRETS", "client_secret.json") or "client_secret.json",
        yt_token_file=env("YT_TOKEN_FILE", "youtube_token.json") or "youtube_token.json",
        max_workers=int(env("MAX_WORKERS", "4") or 4),
        processing_timeout=int(env("PROCESSING_TIMEOUT", "900") or 900),
        log_dir=env("LOG_DIR", "upload-logs") or "upload-logs",
    )
