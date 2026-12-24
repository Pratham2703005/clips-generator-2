"""The unwatched part: queue, posts log, publishers against fake APIs, the mail, the voice step's second chances."""
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
for d in (".", "tools/daily", "tools/voice-maker", "tools/background-maker"):
    sys.path.insert(0, str(ROOT / d))
import common as c  # noqa: E402
import cut_clips  # noqa: E402
import instagram as ig  # noqa: E402
import make_bg  # noqa: E402
import report  # noqa: E402
import solo  # noqa: E402
import story as st  # noqa: E402
import story_queue as q  # noqa: E402
import youtube as yt  # noqa: E402

ROOMMATE, PORSCHE = (next((ROOT / "stories").glob(f"*-{n}")).name for n in ("roommate", "porsche"))
EVERY = [("001-a", ""), ("002-b", ""), ("003-xmas", "2026-12-25"), ("004-c", "")]


@pytest.fixture
def desk(tmp_path, monkeypatch):
    """A posts log, a finished video and made-up secrets, all in a temporary folder."""
    monkeypatch.setattr(c, "path_of", lambda key: tmp_path / f"{key}.json")
    for s in c.SECRETS:
        monkeypatch.setenv(s, f"secret-{s}")
    monkeypatch.setattr(c, "today", lambda: "2027-01-10")
    v = tmp_path / "short.mp4"
    v.write_bytes(b"x" * 1000)
    monkeypatch.setattr(c, "video_of", lambda story: v)
    monkeypatch.setattr(c, "credits_of", lambda story: ["Ride by Someone (https://y), CC BY, cut and cropped"])
    monkeypatch.setattr(ig, "cover_ms", lambda story: 5000)
    monkeypatch.setattr(ig.time, "sleep", lambda s: None)
    monkeypatch.setattr(sys, "argv", ["x", ROOMMATE])
    monkeypatch.setattr(c, "platforms", lambda: ["instagram", "youtube"])
    monkeypatch.setitem(yt.CFG, "channel_id", "")
    return tmp_path


# ---- the queue

def test_queue_goes_in_order_and_keeps_dates():
    assert [s for _, s in q.plan("2026-12-24", EVERY, [])] == ["001-a", "003-xmas", "002-b", "004-c"]


def test_a_missed_date_comes_last_and_the_queue_ends():
    assert [s for _, s in q.plan("2026-12-26", EVERY, [])] == ["001-a", "002-b", "004-c", "003-xmas"]
    assert q.choose("2027-01-01", EVERY, [{"day": "x", "story": n} for n, _ in EVERY]) == ""


def test_a_half_posted_day_keeps_its_story(monkeypatch):
    monkeypatch.setattr(c, "platforms", lambda: ["instagram", "youtube"])
    row = {"day": "2026-12-24", "story": "001-a", "instagram_id": "1"}
    assert q.choose("2026-12-24", EVERY, [row]) == "001-a" and not q.done(row)
    assert q.done({**row, "youtube_id": "2"}) and q.choose("2026-12-26", EVERY, [row]) == "002-b"


# ---- Instagram

class Meta:
    """Instagram's answers. `refuse`: how many uploads fail first."""

    def __init__(self, refuse=0, there=None, story_ok=True):
        self.refuse, self.there, self.story_ok, self.made, self.published = refuse, there or [], story_ok, [], []

    def __call__(self, url, fields=None, body=None, headers=None, method="", raw=False):
        path = url.split("?")[0]
        if "rupload" in path:
            if self.refuse:
                self.refuse -= 1
                raise c.ApiError("ProcessingFailedError")
            return {"success": True}
        if path.endswith("/media") and fields:
            if fields["media_type"] == "STORIES" and not self.story_ok:
                raise c.ApiError("no stories today")
            self.made.append(fields)
            return {"id": f"c{len(self.made)}"}
        if path.endswith("/media"):
            return {"data": self.there}
        if path.endswith("/media_publish"):
            self.published.append(fields["creation_id"])
            return {"id": f"m{len(self.published)}"}
        return {"status_code": "FINISHED", "username": "u", "permalink": "https://instagram.com/reel/1"}


def test_instagram_posts_reel_and_story_once(desk, monkeypatch):
    meta = Meta()
    monkeypatch.setattr(c, "call", meta)
    ig.main()
    ig.main()                                               # a second run the same day
    row = c.posted("2027-01-10")
    assert (len(meta.published), row["instagram_id"], row["instagram_story_id"]) == (2, "m1", "m2")
    assert "trial" not in json.dumps(meta.made) and meta.made[0]["media_type"] == "REELS"


def test_instagram_tries_pieces_then_a_link(desk, monkeypatch):
    meta = Meta(refuse=2)
    monkeypatch.setattr(c, "call", meta)
    monkeypatch.setattr(ig.Hosted, "url", lambda self: "https://signed/video.mp4")
    ig.main()
    assert any(m.get("video_url") == "https://signed/video.mp4" for m in meta.made) and c.posted("2027-01-10")["instagram_id"]


def test_instagram_finds_a_reel_a_dead_run_left(desk, monkeypatch):
    first = c.texts(ROOMMATE, ["A by B (x), CC BY"])["instagram"].split("\n")[0]
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+0000")
    meta = Meta(there=[{"id": "old", "caption": first + "\nmore", "timestamp": now, "permalink": "https://p"}])
    monkeypatch.setattr(c, "call", meta)
    ig.main()
    assert c.posted("2027-01-10")["instagram_id"] == "old" and not any(m["media_type"] == "REELS" for m in meta.made)


def test_a_failed_story_keeps_the_reel(desk, monkeypatch):
    monkeypatch.setattr(c, "call", Meta(story_ok=False))
    ig.main()
    row = c.posted("2027-01-10")
    assert row["instagram_id"] == "m1" and "no stories today" in row["instagram_story_error"]


# ---- YouTube

class Google:
    def __init__(self, channel="UC1"):
        self.channel, self.meta, self.puts = channel, None, 0

    def __call__(self, url, fields=None, body=None, headers=None, method="", raw=False):
        if "oauth2" in url:
            return {"access_token": "t"}
        if "/channels" in url:
            return {"items": [{"id": self.channel, "snippet": {"title": "Ch"}, "contentDetails": {"relatedPlaylists": {"uploads": "UU"}},
                               "statistics": {"subscriberCount": "7"}}]}
        if "/playlistItems" in url:
            raise c.ApiError("playlist not found")
        if method == "PUT":
            self.puts += 1
            return {"id": "vid1", "status": {"uploadStatus": "uploaded", "privacyStatus": "public"}}
        self.meta = json.loads(body)

        class R:
            headers = {"Location": "https://upload/here"}
            __enter__ = lambda s: s  # noqa: E731
            __exit__ = lambda s, *a: None  # noqa: E731
        return R()


def test_youtube_uploads_once_and_says_it_is_ai(desk, monkeypatch):
    g = Google()
    monkeypatch.setattr(c, "call", g)
    yt.main()
    yt.main()
    assert g.puts == 1 and c.posted("2027-01-10")["youtube_url"].endswith("/vid1")
    assert g.meta["status"] == {"privacyStatus": "public", "selfDeclaredMadeForKids": False, "containsSyntheticMedia": True}
    assert "CC BY" in g.meta["snippet"]["description"]


def test_youtube_refuses_another_channel(desk, monkeypatch):
    monkeypatch.setitem(yt.CFG, "channel_id", "UC-ours")
    monkeypatch.setattr(c, "call", Google("UC-other"))
    with pytest.raises(SystemExit, match="another channel"):
        yt.main()


# ---- the mail

def snap(hours, followers, views, at):
    return {"at": (at - timedelta(hours=hours)).isoformat(), "instagram": {"followers": followers, "reels": {"i1": {"views": views}}},
            "youtube": {"followers": 5, "reels": {}}}


def test_mail_shows_failures_and_growth_without_icons(desk):
    at = datetime.now(timezone.utc)
    posts = [{"day": "2027-01-09", "story": PORSCHE, "instagram_id": "i1", "youtube_id": "y1"},
             {"day": "2027-01-10", "story": ROOMMATE, "instagram_id": "i2", "instagram_url": "https://p"}]
    subject, page = report.build(posts, [snap(48, 80, 0, at), snap(24, 100, 100, at)], snap(0, 110, 400, at), ROOMMATE,
                                 {"make": "success", "instagram": "success", "youtube": "failure"}, {}, [("2027-02-28", "x")], at)
    assert subject.startswith("FAILED: ") and "YouTube failed" in page and "+10%" in page and "+200%" in page
    assert not re.search("[\U0001F000-\U0001FAFF☀-➿←-⇿]", subject + page)


def test_with_youtube_alone_nothing_waits_for_or_mentions_instagram(desk, monkeypatch):
    monkeypatch.setattr(c, "platforms", lambda: ["youtube"])
    at, posts = datetime.now(timezone.utc), [{"day": "2027-01-09", "story": PORSCHE, "youtube_id": "y1"},
                                             {"day": "2027-01-10", "story": ROOMMATE, "youtube_id": "y2", "youtube_url": "https://y"}]
    assert q.done(posts[1])
    new = {"at": at.isoformat(), "youtube": {"followers": 5, "reels": {"y1": {"views": 90, "likes": 3, "comments": 1}}}}
    subject, page = report.build(posts, [], new, ROOMMATE, {"make": "success", "instagram": "skipped", "youtube": "success"}, {}, [], at)
    assert "nstagram" not in page and "Posted" in page and ">90<" in page and not subject.startswith("FAILED")


def test_first_mail_has_nothing_to_compare(desk):
    at = datetime.now(timezone.utc)
    subject, page = report.build([], [], {"at": at.isoformat()}, ROOMMATE, {"make": "failure"}, {"YouTube": "no"}, [], at)
    assert "The video was not made" in page and "YouTube gave no numbers" in page and "%" not in re.sub(r"<[^>]+>", "", page)


def test_secrets_never_get_into_the_mail(desk):
    assert "secret-" not in c.scrub("x secret-IG_ACCESS_TOKEN y access_token=abc") and "abc" not in c.scrub("access_token=abc")


# ---- the voice step

TALK = "title: T\nchat: A | me: tyler | them: vanessa\nme (calm): Hello there my friend.\nthem (calm): Goodbye then my friend.\n"
CFG = {"pace": "fast", "slow_retakes": 0, "slow_wps": 0, "solo_pause_trim": 0.1, "models": ["m"]}


def voices(tmp_path, monkeypatch, ask):
    (tmp_path / "s").mkdir()
    (tmp_path / "s" / "script.txt").write_text(TALK, encoding="utf-8")
    monkeypatch.setattr(solo, "ask", ask)
    monkeypatch.setattr(solo, "decode", lambda p, rate=24000: np.full(rate, 0.1, np.float32))
    monkeypatch.setattr(solo, "split", lambda x, lines, m: ([(i / len(lines), (i + 1) / len(lines)) for i in range(len(lines))], []))
    s, work = st.load(tmp_path / "s"), tmp_path / "work"
    work.mkdir()
    return s, work, {"tyler": {"voice": "vt"}, "vanessa": {"voice": "vv"}}


def test_one_failed_voice_keeps_the_other(tmp_path, monkeypatch):
    def ask(voice, lines, cfg, key):
        if voice == "vv":
            raise solo.NoVoice("quota")
        return b"wav", "m"
    s, work, book = voices(tmp_path, monkeypatch, ask)
    with pytest.raises(solo.NoVoice):
        solo.takes(s, book, CFG, work, lambda: "k", lambda: None)
    assert solo.recorded(s, work, "vt", s.chats[0].lines[0], CFG) and not solo.recorded(s, work, "vv", s.chats[0].lines[1], CFG)


def test_kept_recordings_are_used_before_gemini(tmp_path, monkeypatch):
    s, work, book = voices(tmp_path, monkeypatch, lambda *a: pytest.fail("Gemini was asked"))
    (s.folder / "voice").mkdir()
    for ln, v in zip(s.chats[0].lines, ("vt", "vv")):
        (s.folder / "voice" / (solo.line_file(work, v, ln, CFG).stem + ".flac")).write_bytes(b"x")
    solo.takes(s, book, CFG, work, lambda: "k", lambda: None)


# ---- the footage

def test_clips_cover_only_good_approved_seconds():
    good, floor = {"v": 70, "b": 120, "m": 20, "k": 0}, {"v": 10, "b": 120, "m": 20, "k": 0}
    cfg = {"use": {"a": [[2, 20]]}, "min_sheet_view": 50, "min_cut": 2.0, "min_brightness": 62, "max_brightness": 215, "min_motion": 6, "max_black_rows": 0.04}
    assert cut_clips.stretches({"a": [good] * 10 + [floor] * 5 + [good] * 15, "b": [good] * 30}, cfg) == {"a": [(2, 10), (15, 20)]}


def test_a_cut_is_found_in_its_clip():
    clips = {"a-2.mp4": ["a", 2, 10], "a-15.mp4": ["a", 15, 20]}
    assert make_bg.clip_of(clips, ("a", 16.5, 19.0)) == ("a-15.mp4", 1.5)


def test_the_google_client_of_another_env_comes_without_its_channel(tmp_path):
    import authorize_youtube
    (tmp_path / ".env").write_text('# YT_CLIENT_ID=old\nYT_CLIENT_ID="a.b"\nYT_CLIENT_SECRET = s=1\nYT_REFRESH_TOKEN=other\n', encoding="utf-8")
    assert authorize_youtube.client_from_env(tmp_path / ".env") == {"client_id": "a.b", "client_secret": "s=1"}


def test_the_instagram_sign_in_checks_before_it_saves(tmp_path, monkeypatch):
    import authorize_instagram as a
    rights = [{"permission": p, "status": "granted"} for p in a.NEEDED]
    assert a.missing(rights) == [] and a.missing(rights[:2]) == ["instagram_manage_insights"]
    (tmp_path / ".env").write_text("GEMINI_API_KEY_2=k\nIG_USER_ID=old\n", encoding="utf-8")
    monkeypatch.setattr(a.c, "ROOT", tmp_path)
    monkeypatch.setattr(a, "ask", lambda path, token, **f: rights if "permissions" in path else [{"id": "1", "username": "other"}, {"id": "2", "username": "stories"}])
    monkeypatch.setattr(a.getpass, "getpass", lambda q: "EAAx")
    monkeypatch.setattr("builtins.input", lambda q: "y" if "@stories" in q else "n")
    monkeypatch.setattr(a.sys, "argv", ["x"])
    a.main()
    assert (tmp_path / ".env").read_text(encoding="utf-8") == "GEMINI_API_KEY_2=k\nIG_USER_ID=2\nIG_ACCESS_TOKEN=EAAx\n"
