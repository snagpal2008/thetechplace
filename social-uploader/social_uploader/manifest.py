"""Build the list of videos to upload from files, folders, a CSV or a JSON manifest.

Each video can have a sidecar file next to it with the same name and a .json
extension (clip1.mp4 -> clip1.json) holding any of: title, description, tags,
platforms, privacy, publish_at.
"""

from __future__ import annotations

import csv
import json
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

from .models import PRIVACY_VALUES, VIDEO_EXTENSIONS, VideoItem, parse_platforms, parse_tags


def _title_from_filename(path: Path) -> str:
    return path.stem.replace("_", " ").replace("-", " ").strip().capitalize()


def _parse_datetime(value: Any) -> datetime | None:
    if not value:
        return None
    text = str(value).strip().replace("Z", "+00:00")
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        raise ValueError(f"publish_at '{value}' needs a time zone, e.g. 2026-12-20T18:00:00+00:00")
    return dt


def _truthy(value: Any) -> bool:
    return str(value).strip().lower() in ("1", "true", "yes", "y")


def item_from_dict(data: dict[str, Any], base_dir: Path, defaults: dict[str, Any] | None = None) -> VideoItem:
    merged = {**(defaults or {}), **{k: v for k, v in data.items() if v not in (None, "")}}
    file_value = merged.get("file") or merged.get("path")
    if not file_value:
        raise ValueError(f"Row has no 'file': {data}")
    path = Path(file_value).expanduser()
    if not path.is_absolute():
        path = (base_dir / path).resolve()

    sidecar = _read_sidecar(path)
    merged = {**(defaults or {}), **sidecar, **{k: v for k, v in data.items() if v not in (None, "")}}

    privacy = str(merged.get("privacy", "public")).strip().lower()
    if privacy not in PRIVACY_VALUES:
        raise ValueError(f"{path.name}: privacy must be one of {', '.join(PRIVACY_VALUES)}")

    return VideoItem(
        path=path,
        title=str(merged.get("title") or _title_from_filename(path)).strip(),
        description=str(merged.get("description") or "").strip(),
        tags=parse_tags(merged.get("tags")),
        platforms=parse_platforms(merged.get("platforms")),
        privacy=privacy,
        publish_at=_parse_datetime(merged.get("publish_at")),
        youtube_category=str(merged.get("youtube_category") or "22"),
        made_for_kids=_truthy(merged.get("made_for_kids", False)),
    )


def _read_sidecar(video: Path) -> dict[str, Any]:
    sidecar = video.with_suffix(".json")
    if sidecar.exists():
        with sidecar.open(encoding="utf-8") as fh:
            data = json.load(fh)
        if not isinstance(data, dict):
            raise ValueError(f"{sidecar} must hold a JSON object")
        return data
    return {}


def load_manifest(manifest: str | Path, defaults: dict[str, Any] | None = None) -> list[VideoItem]:
    """Read a .csv or .json manifest. Relative file paths are relative to the manifest."""
    path = Path(manifest).expanduser().resolve()
    base = path.parent
    if path.suffix.lower() == ".csv":
        with path.open(newline="", encoding="utf-8-sig") as fh:
            rows = [
                {(k or "").strip().lower(): (v or "").strip() for k, v in row.items()}
                for row in csv.DictReader(fh)
            ]
        rows = [r for r in rows if any(r.values()) and not r.get("file", "").startswith("#")]
    elif path.suffix.lower() == ".json":
        with path.open(encoding="utf-8") as fh:
            data = json.load(fh)
        rows = data.get("videos", data) if isinstance(data, dict) else data
        if isinstance(data, dict) and isinstance(data.get("defaults"), dict):
            defaults = {**data["defaults"], **(defaults or {})}
    else:
        raise ValueError("Manifest must be a .csv or .json file")
    return [item_from_dict(row, base, defaults) for row in rows]


def items_from_paths(paths: Iterable[str | Path], defaults: dict[str, Any] | None = None) -> list[VideoItem]:
    """Files and folders given on the command line. Folders contribute every video inside them."""
    files: list[Path] = []
    for raw in paths:
        p = Path(raw).expanduser().resolve()
        if p.is_dir():
            files.extend(sorted(f for f in p.iterdir() if f.suffix.lower() in VIDEO_EXTENSIONS))
        else:
            files.append(p)
    return [item_from_dict({"file": str(f)}, f.parent, defaults) for f in files]
