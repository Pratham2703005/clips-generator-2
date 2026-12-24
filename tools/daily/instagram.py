"""Posts a finished Short to Instagram as a Reel, and the same video as a story.

  python tools/daily/instagram.py 005-roommate [--dry-run]

Needs IG_ACCESS_TOKEN and IG_USER_ID. Container -> upload -> wait until processed -> publish. Never posts the same day or the
same caption twice. When Meta's upload host refuses the file (it does now and then, for any file), Instagram fetches the video
from a temporary asset of this repo's release instead.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as c  # noqa: E402

CFG = c.config()["instagram"]
GRAPH = f"https://graph.facebook.com/{CFG['api_version']}"


def graph(path: str, fields: dict, post: bool = False) -> dict:
    fields = {**fields, "access_token": c.env("IG_ACCESS_TOKEN")}
    return c.call(f"{GRAPH}/{path}", fields) if post else c.call(f"{GRAPH}/{path}?" + c.urllib.parse.urlencode(fields))


class Hosted:
    """The video as a release asset for a few minutes, made only when it is needed."""

    def __init__(self, video: Path):
        self.video, self.name = video, ""

    def gh(self, *a: str) -> subprocess.CompletedProcess:
        return subprocess.run(["gh", *a], capture_output=True, text=True, cwd=c.ROOT)

    def url(self) -> str:
        repo, tag = os.environ.get("GITHUB_REPOSITORY", ""), CFG["release"]
        if not repo or not shutil.which("gh"):
            raise c.ApiError("the upload host refused the video, and there is no GitHub release to fetch it from here")
        if not self.name:
            if self.gh("release", "view", tag).returncode:
                self.gh("release", "create", tag, "--title", "Uploads (temporary)", "--notes", "Videos sit here for a few minutes.")
            name = f"{self.video.parent.name}-{int(time.time())}.mp4"
            copy = self.video.with_name(name)
            shutil.copyfile(self.video, copy)
            r = self.gh("release", "upload", tag, str(copy), "--clobber")
            copy.unlink()
            if r.returncode:
                raise c.ApiError(f"could not put the video in the release {tag}: {r.stderr.strip()[-200:]}")
            self.name = name
        # the signed link behind the asset: it works for a private repo too, and Meta may not follow github.com's redirect
        found = self.gh("api", f"repos/{repo}/releases/tags/{tag}", "--jq", f'.assets[] | select(.name == "{self.name}") | .url').stdout.strip()
        r = subprocess.run(["curl", "-s", "-o", os.devnull, "-w", "%{redirect_url}", "-H", f"Authorization: Bearer {os.environ.get('GH_TOKEN', '')}",
                            "-H", "Accept: application/octet-stream", found], capture_output=True, text=True)
        if not r.stdout.startswith("https://"):
            raise c.ApiError("GitHub gave no link to the uploaded video")
        return r.stdout.strip()

    def close(self) -> None:
        if self.name:
            self.gh("release", "delete-asset", CFG["release"], self.name, "--yes")


def wait(container: str) -> None:
    end = time.time() + CFG["poll_minutes"] * 60
    while True:
        s = graph(container, {"fields": "status_code,status"})
        if s.get("status_code") == "FINISHED":
            return
        if s.get("status_code") in ("ERROR", "EXPIRED") or time.time() > end:
            raise c.ApiError(f"Instagram did not process the video: {s.get('status') or s.get('status_code')}")
        time.sleep(CFG["poll_seconds"])


def upload(user: str, video: Path, fields: dict, chunk: int) -> str:
    made = graph(f"{user}/media", {**fields, "upload_type": "resumable"}, post=True)
    data = video.read_bytes()
    url = made.get("uri") or f"https://rupload.facebook.com/ig-api-upload/{CFG['api_version']}/{made['id']}"
    step = chunk or len(data)
    for off in range(0, len(data), step):
        c.call(url, body=data[off:off + step], headers={"Authorization": f"OAuth {c.env('IG_ACCESS_TOKEN')}", "offset": str(off),
                                                        "file_size": str(len(data))})
    wait(made["id"])
    return made["id"]


def publish(user: str, video: Path, fields: dict, hosted: Hosted) -> str:
    """The media id. One piece, then small pieces, then a link Instagram fetches itself."""
    ways = [lambda: upload(user, video, fields, 0), lambda: upload(user, video, fields, CFG["chunk_mb"] * 2 ** 20)]
    container, first = "", ""
    for n, way in enumerate(ways, 1):
        try:
            container = way()
            break
        except c.ApiError as e:
            print(f"upload {n} failed: {e}", flush=True)
            first = first or str(e)
            if "(code 190" in str(e) or "(code 10," in str(e) or "(code 200," in str(e):      # the token: another way won't help
                raise
    if not container:
        try:
            container = graph(f"{user}/media", {**fields, "video_url": hosted.url()}, post=True)["id"]
            wait(container)
        except c.ApiError as e:
            raise c.ApiError(f"{first}; then: {e}") from None
    return graph(f"{user}/media_publish", {"creation_id": container}, post=True)["id"]


def already_there(user: str, caption: str) -> dict:
    """The same first line posted in the last 3 days: a run that died before it could write the log."""
    since = datetime.now(timezone.utc) - timedelta(days=3)
    for m in graph(f"{user}/media", {"fields": "id,caption,permalink,timestamp", "limit": 5}).get("data", []):
        when = datetime.fromisoformat(m["timestamp"].replace("+0000", "+00:00"))
        if when > since and (m.get("caption") or "").split("\n")[0] == caption.split("\n")[0]:
            return m
    return {}


def cover_ms(story: str) -> int:
    """The cover: the moment the first picture is on screen."""
    tl = json.loads((c.ROOT / "work" / story / "timeline.json").read_text(encoding="utf-8"))
    t = next((ln["end"] + 0.6 if ln.get("image_after") else ln["start"] + 0.8 for ln in tl["lines"] if ln.get("image")), 2.0)
    return int(min(t, tl["seconds"] - 0.5) * 1000)


def main() -> None:
    story, dry, day = sys.argv[1], "--dry-run" in sys.argv, c.today()
    user = c.env("IG_USER_ID")
    if not user or not c.env("IG_ACCESS_TOKEN"):
        sys.exit("IG_USER_ID and IG_ACCESS_TOKEN are not set")
    caption, row = c.texts(story, c.credits_of(story))["instagram"], c.posted(day)
    try:
        print("account: @" + graph(user, {"fields": "username"}).get("username", "?"), flush=True)
        if dry:
            print(f"--- would post {c.video_of(story).name}, cover at {cover_ms(story) / 1000:.1f} s\n{caption}")
            return
        video = c.video_of(story)
        hosted = Hosted(video)
        try:
            if not row.get("instagram_id"):
                m = already_there(user, caption)
                mid = m.get("id") or publish(user, video, {"media_type": "REELS", "caption": caption, "thumb_offset": str(cover_ms(story))}, hosted)
                row = c.record(day, story, instagram_id=mid, instagram_at=c.now())       # first the id: what follows may fail
                link = m.get("permalink") or graph(mid, {"fields": "permalink"}).get("permalink", "")
                row = c.record(day, story, instagram_url=link)
            print("reel:", row.get("instagram_url") or row["instagram_id"], flush=True)
            if CFG["story"] and not row.get("instagram_story_id"):
                try:                                        # a refused story never undoes the reel
                    c.record(day, story, instagram_story_id=publish(user, video, {"media_type": "STORIES"}, hosted), instagram_story_error="")
                    print("story: posted", flush=True)
                except c.ApiError as e:
                    c.record(day, story, instagram_story_error=str(e)[:200])
                    print(f"story not posted: {e}", flush=True)
        finally:
            hosted.close()
    except c.ApiError as e:
        sys.exit(f"Instagram: {e}")


if __name__ == "__main__":
    main()
