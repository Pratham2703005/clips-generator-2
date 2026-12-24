"""What the daily tools share: settings, secrets, the posts log, and one way to call an API."""
from __future__ import annotations

import json
import os
import re
import socket
import sys
import tomllib
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
import story as st  # noqa: E402

IST = timezone(timedelta(hours=5, minutes=30))
SECRETS = ("IG_ACCESS_TOKEN", "IG_USER_ID", "YT_CLIENT_ID", "YT_CLIENT_SECRET", "YT_REFRESH_TOKEN", "SMTP_USER", "SMTP_PASSWORD",
           "REPORT_TO", "GEMINI_API_KEY_2")
if sys.platform == "win32":        # IPv6 hangs on this PC (2026-12-02)
    _gai = socket.getaddrinfo
    socket.getaddrinfo = lambda h, p, f=0, *a, **k: _gai(h, p, socket.AF_INET, *a, **k)


class ApiError(RuntimeError):
    pass


def config() -> dict:
    return tomllib.loads((HERE / "config.toml").read_text(encoding="utf-8"))


def platforms() -> list[str]:
    """Where the Shorts go: "instagram", "youtube" (user, 2026-12-24: only YouTube for now)."""
    return config()["platforms"]


def env(name: str) -> str:
    """A secret: from the environment, else from the repo's .env. "" when it is nowhere."""
    if os.environ.get(name, "").strip():
        return os.environ[name].strip()
    f = ROOT / ".env"
    for raw in f.read_text(encoding="utf-8").splitlines() if f.is_file() else []:
        if m := re.match(rf"^\s*{name}\s*=\s*(.*?)\s*$", raw):
            return m.group(1).strip("'\"")
    return ""


def scrub(text: str) -> str:
    """No secret ever reaches a log or a mail."""
    for name in SECRETS:
        if (v := env(name)) and len(v) > 5:
            text = text.replace(v, "***")
    return re.sub(r"(access_token|key)=[^&\s\"']+", r"\1=***", text)


def today() -> str:
    return datetime.now(IST).strftime("%Y-%m-%d")


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def path_of(key: str) -> Path:
    return (HERE / config()["log"][key]).resolve()


def read(key: str) -> list[dict]:
    p = path_of(key)
    return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else []


def write(key: str, rows: list[dict]) -> None:
    p = path_of(key)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("[\n" + ",\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n]\n", encoding="utf-8")


def record(day: str, story: str, **new) -> dict:
    """Adds to the day's entry in the posts log and saves it at once."""
    rows = read("posts")
    row = next((r for r in rows if r["day"] == day), None)
    if row is None:
        row = {"day": day, "story": story}
        rows.append(row)
    row.update(new)
    write("posts", rows)
    return row


def posted(day: str) -> dict:
    return next((r for r in read("posts") if r["day"] == day), {})


def call(url: str, fields: dict | None = None, body: bytes | None = None, headers: dict | None = None, method: str = "", raw: bool = False):
    """GET, or POST when there are fields or a body. Errors carry the service's own words, never the URL's query."""
    data = body if body is not None else urllib.parse.urlencode(fields).encode() if fields is not None else None
    req = urllib.request.Request(url, data=data, headers=headers or {}, method=method or None)
    where = urllib.parse.urlparse(url).path
    try:
        r = urllib.request.urlopen(req, timeout=600)
        return r if raw else json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        text = e.read().decode("utf-8", "replace")
        try:
            j = json.loads(text)
            err = j.get("error") or j.get("debug_info") or j
            text = f"{err.get('message', err)} (code {err.get('code')}, subcode {err.get('error_subcode')})" if isinstance(err, dict) \
                else f"{err}: {j.get('error_description', '')}"
        except (ValueError, AttributeError):
            pass
        raise ApiError(scrub(f"{where}: HTTP {e.code}: {text[:500]}")) from None
    except (OSError, TimeoutError) as e:
        raise ApiError(scrub(f"{where}: {e}")) from None


def nice(title: str) -> str:
    """HE EVICTED THE WRONG GRANDMA -> He evicted the wrong grandma (capitals read as shouting in a caption)."""
    keep = {"HOA": "HOA", "I": "I", "TV": "TV", "DJ": "DJ", "IM": "I'm", "KAYLA": "Kayla", "CHRISTMAS": "Christmas"}
    words = [keep.get(re.sub(r"[^A-Z]", "", w), w if re.search(r"\d", w) else w.lower()) for w in title.split()]
    out = " ".join(words)
    return re.sub(r"(^\W*|[.!?] )([a-z])", lambda m: m.group(1) + m.group(2).upper(), out)


def texts(story: str, credits: list[str]) -> dict[str, str]:
    """Title, YouTube description and Instagram caption of a story."""
    t, s = config()["text"], st.load(ROOT / "stories" / story)
    n = int(re.match(r"\d+", story).group()) if re.match(r"\d+", story) else 0
    head = f"{nice(s.title)}\n{t['asks'][n % len(t['asks'])]}"
    foot = "Fictional story. AI voices and pictures.\nBackground video (CC BY 3.0, cut and cropped):\n" + "\n".join(credits)
    short = "Fictional story. AI voices and pictures. Background video CC BY 3.0, cropped: " + \
        ", ".join(dict.fromkeys(c.split(" by ")[-1].split(" (")[0] for c in credits))
    return {"title": f"{s.title[:90]} #shorts", "youtube": f"{head}\n\n{foot}\n\n{' '.join(t['hashtags'][:3])}",
            "instagram": f"{head}\n\n{' '.join(t['hashtags'][:5])}\n\n{short}"}


def credits_of(story: str) -> list[str]:
    return json.loads((ROOT / "work" / story / "bg.json").read_text(encoding="utf-8"))["credits"]


def video_of(story: str) -> Path:
    v = ROOT / "work" / story / "short.mp4"
    if not v.is_file():
        sys.exit(f"no video at {v}")
    return v
