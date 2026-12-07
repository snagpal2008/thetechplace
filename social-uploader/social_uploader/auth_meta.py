"""Turn a short-lived Facebook user token into a non-expiring Page token and find the Instagram account.

Get the short-lived user token from the Graph API Explorer
(https://developers.facebook.com/tools/explorer/) with your app selected and these permissions:
pages_show_list, pages_read_engagement, pages_manage_posts, publish_video,
instagram_basic, instagram_content_publish, business_management.
"""

from __future__ import annotations

from pathlib import Path

import requests

GRAPH = "https://graph.facebook.com"


def _get(url: str, **params) -> dict:
    resp = requests.get(url, params=params, timeout=60)
    body = resp.json()
    if "error" in body:
        raise RuntimeError(body["error"].get("message", body["error"]))
    return body


def exchange(app_id: str, app_secret: str, user_token: str, version: str) -> list[dict]:
    """Returns one entry per Page: id, name, page token, linked Instagram id/username."""
    long_lived = _get(
        f"{GRAPH}/{version}/oauth/access_token",
        grant_type="fb_exchange_token", client_id=app_id, client_secret=app_secret,
        fb_exchange_token=user_token,
    )["access_token"]
    # Page tokens fetched with a long-lived user token do not expire.
    pages = _get(f"{GRAPH}/{version}/me/accounts", access_token=long_lived,
                 fields="id,name,access_token,instagram_business_account{id,username}", limit=100)
    result = []
    for page in pages.get("data", []):
        ig = page.get("instagram_business_account") or {}
        result.append({
            "page_id": page["id"],
            "page_name": page.get("name", ""),
            "page_token": page["access_token"],
            "ig_user_id": ig.get("id", ""),
            "ig_username": ig.get("username", ""),
        })
    return result


def write_env(env_path: Path, values: dict[str, str]) -> None:
    """Set keys in a .env file, keeping every other line as it was."""
    lines = env_path.read_text(encoding="utf-8").splitlines() if env_path.exists() else []
    seen = set()
    for i, line in enumerate(lines):
        key = line.split("=", 1)[0].strip()
        if key in values:
            lines[i] = f"{key}={values[key]}"
            seen.add(key)
    lines += [f"{k}={v}" for k, v in values.items() if k not in seen]
    env_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    try:
        env_path.chmod(0o600)
    except OSError:
        pass
