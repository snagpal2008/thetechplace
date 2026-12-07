"""Runs every (video, platform) upload in parallel and records the results."""

from __future__ import annotations

import csv
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import Callable

from . import media
from .config import Settings
from .models import UploadResult, VideoItem
from .platforms import UploadError, make_uploader

LogFn = Callable[[str], None]
ProgressEvent = Callable[[str, str, float], None]  # (video name, platform, 0..1)


def plan(items: list[VideoItem], settings: Settings, log: LogFn = print) -> tuple[list[tuple[VideoItem, str]], list[UploadResult]]:
    """Check files and credentials. Returns the jobs to run and the results of jobs that cannot run."""
    jobs: list[tuple[VideoItem, str]] = []
    skipped: list[UploadResult] = []
    for item in items:
        errors, warnings = media.check(item.path, item.platforms)
        for w in warnings:
            log(f"  ! {item.name}: {w}")
        for platform in item.platforms:
            platform_errors = [e for e in errors if _applies(e, platform)]
            missing = settings.missing_for(platform)
            if missing:
                platform_errors.append(f"missing settings: {', '.join(missing)}")
            if platform_errors:
                skipped.append(UploadResult(item.name, platform, False, error="; ".join(platform_errors)))
            else:
                jobs.append((item, platform))
    return jobs, skipped


def _applies(error: str, platform: str) -> bool:
    label = {"youtube": "YouTube", "facebook": "Facebook:", "facebook_reels": "Facebook Reels",
             "instagram_reels": "Instagram Reels"}[platform]
    if error.startswith("File not found"):
        return True
    return error.startswith(label)


def run(items: list[VideoItem], settings: Settings, *, dry_run: bool = False, log: LogFn = print,
        on_progress: ProgressEvent | None = None, workers: int | None = None) -> list[UploadResult]:
    jobs, results = plan(items, settings, log)
    for r in results:
        log(f"  x {r.video} -> {r.platform}: {r.error}")

    log(f"{len(jobs)} upload(s) to run across {len(items)} video(s)" + (" (dry run)" if dry_run else ""))
    if dry_run:
        for item, platform in jobs:
            log(f"  - {item.name} -> {platform}: \"{item.title}\" [{item.privacy}]")
        return _ordered(results + [UploadResult(i.name, p, True, note="dry run") for i, p in jobs], items)

    lock = threading.Lock()
    last_logged: dict[tuple[str, str], int] = {}

    def job(item: VideoItem, platform: str) -> UploadResult:
        started = time.monotonic()

        def progress(fraction: float) -> None:
            if on_progress:
                on_progress(item.name, platform, fraction)
            step = int(fraction * 4)  # log at 25 % steps
            with lock:
                if step > last_logged.get((item.name, platform), -1) and 0 < fraction < 1:
                    last_logged[(item.name, platform)] = step
                    log(f"  … {item.name} -> {platform}: {fraction:.0%}")

        log(f"  > {item.name} -> {platform}: uploading")
        try:
            result = make_uploader(platform, settings).upload(item, progress)
        except UploadError as exc:
            result = UploadResult(item.name, platform, False, error=str(exc))
        except Exception as exc:  # keep the batch going whatever one upload does
            result = UploadResult(item.name, platform, False, error=f"{type(exc).__name__}: {exc}")
        result.seconds = round(time.monotonic() - started, 1)
        if on_progress:
            on_progress(item.name, platform, 1.0 if result.ok else -1.0)
        if result.ok:
            log(f"  ✓ {item.name} -> {platform}: {result.url or result.post_id}"
                + (f" ({result.note})" if result.note else ""))
        else:
            log(f"  x {item.name} -> {platform}: {result.error}")
        return result

    with ThreadPoolExecutor(max_workers=max(1, workers or settings.max_workers)) as pool:
        futures = [pool.submit(job, item, platform) for item, platform in jobs]
        for future in as_completed(futures):
            results.append(future.result())

    return _ordered(results, items)


def _ordered(results: list[UploadResult], items: list[VideoItem]) -> list[UploadResult]:
    """Same order as the input: video by video, platform by platform."""
    order = {(i.name, p): n for n, (i, p) in enumerate((i, p) for i in items for p in i.platforms)}
    return sorted(results, key=lambda r: order.get((r.video, r.platform), 0))


def save_report(results: list[UploadResult], log_dir: str) -> Path:
    folder = Path(log_dir)
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    csv_path = folder / f"results-{stamp}.csv"
    rows = [asdict(r) for r in results]
    with csv_path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(UploadResult.__dataclass_fields__))
        writer.writeheader()
        writer.writerows(rows)
    (folder / f"results-{stamp}.json").write_text(json.dumps(rows, indent=2), encoding="utf-8")
    return csv_path


def summary(results: list[UploadResult]) -> str:
    ok = sum(r.ok for r in results)
    lines = [f"Done: {ok} succeeded, {len(results) - ok} failed"]
    for r in results:
        mark = "OK  " if r.ok else "FAIL"
        detail = (r.url or r.post_id or r.note or "") if r.ok else r.error
        lines.append(f"  {mark} {r.platform:<16} {r.video:<30} {detail}")
    return "\n".join(lines)
