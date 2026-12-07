"""Command line: upload, batch, auth, check, gui."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__
from .config import load_settings
from .manifest import items_from_paths, load_manifest
from .models import PLATFORMS, PRIVACY_VALUES
from .runner import run, save_report, summary


def _defaults(args: argparse.Namespace) -> dict:
    d = {}
    for key in ("title", "description", "tags", "platforms", "privacy", "publish_at"):
        value = getattr(args, key, None)
        if value:
            d[key] = value
    return d


def _add_common(p: argparse.ArgumentParser) -> None:
    p.add_argument("-p", "--platforms", help=f"comma list or 'all' (default all): {', '.join(PLATFORMS)}")
    p.add_argument("--privacy", choices=PRIVACY_VALUES, help="default public")
    p.add_argument("--tags", help="comma-separated tags / hashtags")
    p.add_argument("--description", help="description / caption for every video")
    p.add_argument("--publish-at", dest="publish_at", help="schedule, ISO time with zone, e.g. 2026-12-20T18:00:00+00:00")
    p.add_argument("--workers", type=int, help="uploads to run at the same time (default MAX_WORKERS or 4)")
    p.add_argument("--dry-run", action="store_true", help="check everything, upload nothing")
    p.add_argument("--env", default=".env", help="settings file (default .env)")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="social_uploader",
        description="Upload videos to YouTube Shorts, Facebook, Facebook Reels and Instagram Reels in one go.",
    )
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command", required=True)

    up = sub.add_parser("upload", help="upload video files and/or folders of videos")
    up.add_argument("paths", nargs="+", help="video files or folders")
    up.add_argument("--title", help="title for every video (default: from the file name or sidecar .json)")
    _add_common(up)

    batch = sub.add_parser("batch", help="upload the videos listed in a CSV or JSON manifest")
    batch.add_argument("manifest", help="videos.csv or videos.json")
    _add_common(batch)

    auth = sub.add_parser("auth", help="sign in to a platform")
    auth_sub = auth.add_subparsers(dest="service", required=True)
    yt = auth_sub.add_parser("youtube", help="open the browser to sign in to YouTube; saves the token")
    yt.add_argument("--env", default=".env")
    meta = auth_sub.add_parser("meta", help="get a non-expiring Page token and the Instagram account id")
    meta.add_argument("--app-id", required=True)
    meta.add_argument("--app-secret", required=True)
    meta.add_argument("--user-token", required=True, help="short-lived user token from Graph API Explorer")
    meta.add_argument("--page", help="Page id or name to use when you manage several")
    meta.add_argument("--write-env", action="store_true", help="save the values into the .env file")
    meta.add_argument("--env", default=".env")

    chk = sub.add_parser("check", help="test the saved credentials for each platform")
    chk.add_argument("--env", default=".env")

    gui = sub.add_parser("gui", help="open the desktop window")
    gui.add_argument("--env", default=".env")

    args = parser.parse_args(argv)
    settings = load_settings(args.env)

    if args.command in ("upload", "batch"):
        defaults = _defaults(args)
        try:
            items = (items_from_paths(args.paths, defaults) if args.command == "upload"
                     else load_manifest(args.manifest, defaults))
        except (ValueError, OSError) as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 2
        if not items:
            print("No videos found.", file=sys.stderr)
            return 2
        results = run(items, settings, dry_run=args.dry_run, workers=args.workers)
        print()
        print(summary(results))
        if not args.dry_run:
            print(f"\nReport saved to {save_report(results, settings.log_dir)}")
        return 0 if all(r.ok for r in results) else 1

    if args.command == "auth" and args.service == "youtube":
        from .platforms.youtube import get_credentials

        get_credentials(settings, interactive=True)
        print(f"YouTube signed in; token saved to {settings.yt_token_file}")
        return 0

    if args.command == "auth" and args.service == "meta":
        from .auth_meta import exchange, write_env

        pages = exchange(args.app_id, args.app_secret, args.user_token, settings.graph_version)
        if args.page:
            pages = [p for p in pages if args.page in (p["page_id"], p["page_name"])]
        if not pages:
            print("No Facebook Pages found for this token (check pages_show_list permission).", file=sys.stderr)
            return 1
        for p in pages:
            ig = f"Instagram @{p['ig_username']} ({p['ig_user_id']})" if p["ig_user_id"] else "no Instagram linked"
            print(f"Page: {p['page_name']} ({p['page_id']}) - {ig}")
        if len(pages) > 1 and args.write_env:
            print("Several Pages found; re-run with --page <id or name> to choose one.", file=sys.stderr)
            return 1
        if args.write_env:
            p = pages[0]
            write_env(Path(args.env), {"FB_PAGE_ID": p["page_id"], "FB_PAGE_TOKEN": p["page_token"],
                                       "IG_USER_ID": p["ig_user_id"]})
            print(f"Saved FB_PAGE_ID, FB_PAGE_TOKEN and IG_USER_ID to {args.env}")
        else:
            print("Re-run with --write-env to save these to .env")
        return 0

    if args.command == "check":
        return _check(settings)

    if args.command == "gui":
        from .gui import launch

        launch(settings)
        return 0
    return 2


def _check(settings) -> int:
    from .platforms.meta import GraphClient
    from .platforms.base import UploadError

    ok = True
    if settings.fb_page_id and settings.fb_page_token:
        try:
            page = GraphClient(settings.fb_page_token, settings.graph_version, retries=1).get(
                settings.fb_page_id, fields="name")
            print(f"Facebook: OK - Page '{page.get('name')}'")
        except UploadError as exc:
            ok = False
            print(f"Facebook: FAIL - {exc}")
    else:
        print("Facebook: not set up (FB_PAGE_ID / FB_PAGE_TOKEN)")
    if settings.ig_user_id and settings.instagram_token:
        try:
            ig = GraphClient(settings.instagram_token, settings.graph_version, retries=1).get(
                settings.ig_user_id, fields="username")
            print(f"Instagram: OK - @{ig.get('username')}")
        except UploadError as exc:
            ok = False
            print(f"Instagram: FAIL - {exc}")
    else:
        print("Instagram: not set up (IG_USER_ID)")
    try:
        from .platforms.youtube import build_service

        channels = build_service(settings, interactive=False).channels().list(part="snippet", mine=True).execute()
        names = [c["snippet"]["title"] for c in channels.get("items", [])]
        print(f"YouTube: OK - channel {', '.join(names) or '(none found)'}")
    except Exception as exc:
        ok = False
        print(f"YouTube: FAIL - {exc}")
    return 0 if ok else 1
