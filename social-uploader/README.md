# Social video uploader

Upload many videos at once to **YouTube Shorts**, **Facebook (Page video)**, **Facebook Reels** and **Instagram Reels**, using each platform's official API. Every video goes to every platform you pick, several uploads at a time, and you get a results report at the end.

- Command line or a small desktop window
- Upload a list of files, whole folders, or a CSV/JSON list with a title, description, tags and platforms per video
- Checks each video before uploading (length, orientation) and skips only the platforms it would fail on
- Schedules posts on YouTube and Facebook (`publish_at`)
- Retries short network and server errors; never re-sends a "publish" step, so nothing is posted twice
- Saves a CSV and JSON report of every upload (link or error) in `upload-logs/`

## 1. Install

Python 3.10 or newer.

```bash
cd social-uploader
```

```bash
python -m venv .venv && source .venv/bin/activate
```

(On Windows: `.venv\Scripts\activate`.)

```bash
pip install -r requirements.txt
```

```bash
cp .env.example .env
```

Optional: install `ffmpeg` so videos are checked before upload. For the desktop window on Linux, also `sudo apt install python3-tk`.

## 2. Connect your accounts (once)

### YouTube

1. In [Google Cloud Console](https://console.cloud.google.com/), create a project and enable **YouTube Data API v3**.
2. Under **APIs & Services → OAuth consent screen**, set it up and add your Google account as a test user.
3. Under **Credentials**, create an **OAuth client ID** of type **Desktop app**. Download the JSON and save it as `client_secret.json` in this folder.
4. Sign in (opens your browser once; the token is saved to `youtube_token.json` and refreshed automatically):

```bash
python -m social_uploader auth youtube
```

### Facebook and Instagram (Meta)

You need a **Facebook Page**, and for Instagram an **Instagram professional (Business or Creator) account linked to that Page**.

1. At [developers.facebook.com](https://developers.facebook.com/apps/), create an app (type **Business**) and add the **Facebook Login for Business** and **Instagram** (Instagram API with Facebook Login) products.
2. Open the [Graph API Explorer](https://developers.facebook.com/tools/explorer/), choose your app, and generate a **User token** with these permissions:
   `pages_show_list`, `pages_read_engagement`, `pages_manage_posts`, `publish_video`, `instagram_basic`, `instagram_content_publish`, `business_management`.
3. Exchange it for a Page token that does not expire, and save it with the Page and Instagram IDs into `.env`:

```bash
python -m social_uploader auth meta --app-id YOUR_APP_ID --app-secret YOUR_APP_SECRET --user-token PASTE_TOKEN --write-env
```

If you manage several Pages, add `--page "Page name"`.

### Check everything is connected

```bash
python -m social_uploader check
```

## 3. Upload

### Several files or a whole folder, to every platform

```bash
python -m social_uploader upload videos/ clip4.mp4 --tags "tech,tips" --platforms all
```

Titles come from the file name (`best_budget_phone.mp4` → "Best budget phone") unless you give `--title`, or put a **sidecar file** next to the video with the same name: `best_budget_phone.json`

```json
{ "title": "Is this the best budget phone?", "description": "Full review on the channel.", "tags": ["phones", "review"], "platforms": "youtube,instagram_reels" }
```

### A list with different text for each video

```bash
python -m social_uploader batch videos.csv
```

`videos.csv` (see `videos.example.csv`):

| column | meaning |
|---|---|
| `file` | path to the video, relative to the CSV |
| `title` | title (YouTube adds `#Shorts` automatically) |
| `description` | description / caption text |
| `tags` | `tech;tips` – also added as hashtags |
| `platforms` | `all`, or any of `youtube`, `facebook`, `facebook_reels`, `instagram_reels` (separated by `;`). Short names work: `yt`, `fb`, `fb_reels`, `ig` |
| `privacy` | `public`, `unlisted` or `private` |
| `publish_at` | optional schedule, e.g. `2026-12-20T18:00:00+00:00` |

A JSON list works too: `{"defaults": {"tags": ["tech"]}, "videos": [{"file": "a.mp4", "title": "..."}]}`.

### Useful options

- `--dry-run`: check every video and setting, upload nothing
- `--workers 6`: how many uploads run at the same time (default 4)
- `--privacy unlisted`, `--publish-at ...`, `--description ...`: apply to every video without its own value

### Desktop window

```bash
python -m social_uploader gui
```

Add videos (or open a CSV), click a row to edit its title, description, tags, privacy and platforms, then **Upload all**. Progress and results appear in the window.

## What each platform does with your video

| Platform | How it's uploaded | Limits checked |
|---|---|---|
| YouTube Shorts | YouTube Data API `videos.insert`, resumable | Shorts must be vertical or square and up to 3 minutes; otherwise it posts as a normal video (warning) |
| Facebook video | Graph API chunked upload to the Page's `/videos` | – |
| Facebook Reels | Graph API `/video_reels` + `rupload.facebook.com` | 3–90 seconds, vertical recommended |
| Instagram Reels | Graph API resumable container + `media_publish` | 3 seconds – 15 minutes, vertical recommended |

`unlisted`/`private` mean: private or unlisted on YouTube, unpublished on Facebook, a draft Reel on Facebook Reels. Instagram has no private posts or scheduling in its API, so those videos are published straight away (the report notes it).

## Things to know

- **YouTube quota:** an upload uses a large share of the default 10,000 daily API units (check the current cost in Google's quota calculator), so only a handful of uploads fit in a day per Google project. You can request more quota in the Cloud Console. If you hit it, the report says so and the rest of the batch still goes to the other platforms.
- **YouTube verification:** until your Google project passes Google's API audit, videos uploaded through the API by an unverified project are locked to **private**. Apply for the audit under the YouTube API Services form.
- **Meta app review:** with your app in development mode you can post to Pages and Instagram accounts you administer. To let other people's accounts use it, the permissions above need Meta's app review.
- **Instagram limit:** Meta caps how many posts an account can publish through the API in 24 hours; the error in the report tells you if you hit it.
- **Graph API version:** set `META_GRAPH_VERSION` in `.env` if Meta retires the default (`v24.0`).
- **Keep secrets private:** `.env`, `client_secret.json` and `youtube_token.json` are in `.gitignore`. Don't commit them.

## Tests

```bash
pip install pytest
```

```bash
python -m pytest
```

The tests mock every API, so they need no accounts or network.
