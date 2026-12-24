"""Uploads a finished Short to YouTube.

  python tools/daily/youtube.py 005-roommate [--dry-run]

Needs YT_CLIENT_ID, YT_CLIENT_SECRET and YT_REFRESH_TOKEN (authorize_youtube.py makes them). Marked as containing AI-made media,
not for children. Never uploads the same day or the same title twice.
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as c  # noqa: E402

CFG = c.config()["youtube"]
API = "https://www.googleapis.com/youtube/v3"
UPLOAD = "https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status"


def token() -> str:
    ids = {"client_id": c.env("YT_CLIENT_ID"), "client_secret": c.env("YT_CLIENT_SECRET"), "refresh_token": c.env("YT_REFRESH_TOKEN")}
    if not all(ids.values()):
        raise c.ApiError("YT_CLIENT_ID, YT_CLIENT_SECRET and YT_REFRESH_TOKEN are not all set")
    try:
        return c.call("https://oauth2.googleapis.com/token", {**ids, "grant_type": "refresh_token"})["access_token"]
    except c.ApiError as e:
        raise c.ApiError(f"the sign-in was refused ({e}): run tools/daily/authorize_youtube.py again, "
                         "and check that the Google app is 'In production'") from None


def get(path: str, tok: str, **q) -> dict:
    return c.call(f"{API}/{path}?" + c.urllib.parse.urlencode(q), headers={"Authorization": f"Bearer {tok}"})


def channel(tok: str) -> dict:
    ch = (get("channels", tok, part="snippet,contentDetails,statistics", mine="true").get("items") or [{}])[0]
    if not ch:
        raise c.ApiError("this Google account has no YouTube channel")
    if CFG["channel_id"] and ch["id"] != CFG["channel_id"]:
        raise c.ApiError(f"signed in to another channel ({ch['snippet']['title']}): nothing uploaded")
    return ch


def metadata(story: str, credits: list[str]) -> dict:
    t = c.texts(story, credits)
    return {"snippet": {"title": t["title"], "description": t["youtube"].replace("<", "").replace(">", ""), "tags": CFG["tags"],
                        "categoryId": CFG["category_id"], "defaultLanguage": "en", "defaultAudioLanguage": "en"},
            "status": {"privacyStatus": CFG["privacy"], "selfDeclaredMadeForKids": False, "containsSyntheticMedia": True}}


def already_there(tok: str, ch: dict, title: str) -> str:
    since = datetime.now(timezone.utc) - timedelta(days=3)
    try:
        items = get("playlistItems", tok, part="snippet", maxResults=5,
                    playlistId=ch["contentDetails"]["relatedPlaylists"]["uploads"]).get("items", [])
    except c.ApiError:                                      # a channel without videos has no uploads list yet
        return ""
    for i in items:
        s = i["snippet"]
        if s["title"] == title and datetime.fromisoformat(s["publishedAt"].replace("Z", "+00:00")) > since:
            return s["resourceId"]["videoId"]
    return ""


def upload(tok: str, video: Path, meta: dict) -> str:
    size, head = video.stat().st_size, {"Authorization": f"Bearer {tok}"}
    with c.call(UPLOAD, body=json.dumps(meta).encode(), raw=True, headers={**head, "Content-Type": "application/json; charset=UTF-8",
                "X-Upload-Content-Type": "video/mp4", "X-Upload-Content-Length": str(size)}) as r:
        where = r.headers["Location"]
    got = c.call(where, body=video.read_bytes(), method="PUT", headers={**head, "Content-Type": "video/mp4"})
    if got.get("status", {}).get("uploadStatus") in ("failed", "rejected"):
        raise c.ApiError(f"YouTube refused the video: {got['status']}")
    if got.get("status", {}).get("privacyStatus") != CFG["privacy"]:
        print(f"warning: YouTube made it {got['status'].get('privacyStatus')}, not {CFG['privacy']}", flush=True)
    return got["id"]


def main() -> None:
    story, dry, day = sys.argv[1], "--dry-run" in sys.argv, c.today()
    meta = metadata(story, c.credits_of(story))
    try:
        tok = token()
        ch = channel(tok)
        print(f"channel: {ch['snippet']['title']}", flush=True)
        if dry:
            print(f"--- would upload {c.video_of(story).name}\n{json.dumps(meta, indent=1, ensure_ascii=False)}")
            return
        row = c.posted(day)
        if not row.get("youtube_id"):
            vid = already_there(tok, ch, meta["snippet"]["title"]) or upload(tok, c.video_of(story), meta)
            row = c.record(day, story, youtube_id=vid, youtube_url=f"https://www.youtube.com/shorts/{vid}", youtube_at=c.now())
        print("short:", row["youtube_url"], flush=True)
    except c.ApiError as e:
        sys.exit(f"YouTube: {e}")


if __name__ == "__main__":
    main()
