"""Which Shorts of a channel exploded, and what do they say? For studying structure before a writing session; never to copy words.

  python tools/hit-finder/hits.py @Dozzektext                 every Short by views (work/hits/<channel>.json)
  python tools/hit-finder/hits.py @Dozzektext --read 12       plus captions of the 12 best and the 8 worst

Views come from the channel page's own labels ("13 million views"), so no key and no download.
"""
from __future__ import annotations

import argparse
import json
import re
import socket
import subprocess
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

OUT = Path(__file__).resolve().parents[2] / "work" / "hits"
_gai = socket.getaddrinfo          # IPv6 hangs on this PC (2026-12-02)
socket.getaddrinfo = lambda h, p, f=0, *a, **k: _gai(h, p, socket.AF_INET, *a, **k)
HEAD = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36", "Accept-Language": "en-US,en;q=0.9",
        "Cookie": "SOCS=CAI"}
TIMES = {None: 1, "thousand": 1e3, "million": 1e6, "billion": 1e9, "K": 1e3, "M": 1e6, "B": 1e9}
VIEWS = r",?\s*([\d.,]+)\s*(thousand|million|billion|K|M|B)?\s*views"


def get(url: str, body: dict | None = None) -> str:
    h = {**HEAD, **({"Content-Type": "application/json"} if body else {})}
    return urllib.request.urlopen(urllib.request.Request(url, json.dumps(body).encode() if body else None, h), timeout=30).read().decode("utf-8", "replace")


def walk(o):
    if isinstance(o, dict):
        yield o
        for v in o.values():
            yield from walk(v)
    elif isinstance(o, list):
        for v in o:
            yield from walk(v)


def shorts(d: dict) -> dict:
    out = {}
    for o in walk(d):
        if s := o.get("shortsLockupViewModel"):
            label, vid = s.get("accessibilityText", ""), re.search(r'"videoId": "([\w-]{11})"', json.dumps(s))
            if vid:
                m = re.search(VIEWS, label)
                out[vid.group(1)] = {"views": int(float(m.group(1).replace(",", "")) * TIMES[m.group(2)]) if m else 0,
                                     "title": re.split(VIEWS, label)[0]}
    return out


def more(d: dict) -> str | None:
    for o in walk(d):
        t = o.get("continuationItemRenderer", {}).get("continuationEndpoint", {}).get("continuationCommand", {}).get("token")
        if t:
            return t
    return None


def channel(name: str) -> dict:
    page = get(f"https://www.youtube.com/{name}/shorts")
    d = json.loads(re.search(r"var ytInitialData = (\{.*?\});</script>", page, re.S).group(1))
    ver = re.search(r'"INNERTUBE_CLIENT_VERSION":"([^"]+)"', page).group(1)
    popular = [c["chipViewModel"] for c in walk(d) if "chipViewModel" in c and "opular" in json.dumps(c["chipViewModel"].get("text", ""))]
    out = shorts(d)
    tok = popular[0]["tapCommand"]["innertubeCommand"]["continuationCommand"]["token"] if popular else more(d)
    for _ in range(30):
        if not tok:
            break
        d = json.loads(get("https://www.youtube.com/youtubei/v1/browse?prettyPrint=false", {
            "context": {"client": {"clientName": "WEB", "clientVersion": ver, "hl": "en", "gl": "US"}}, "continuation": tok}))
        new = shorts(d)
        if not new:
            break
        out.update(new)
        tok = more(d)
    return out


def caption(vid: str) -> str:
    subprocess.run([sys.executable, "-m", "yt_dlp", "-4", "-q", "--no-warnings", "--skip-download", "--write-auto-subs", "--write-subs", "--sub-langs",
                    "en-orig,en", "--sub-format", "json3", "-o", str(OUT / "%(id)s"), "--", vid], capture_output=True, timeout=60)
    for f in sorted(OUT.glob(f"{vid}.*.json3"), reverse=True):
        ev = json.loads(f.read_text(encoding="utf-8"))["events"]
        return re.sub(r"\s+", " ", " ".join("".join(s.get("utf8", "") for s in e.get("segs", [])) for e in ev if e.get("segs")))
    return "(no captions)"


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("channel")
    p.add_argument("--read", type=int, default=0)
    a = p.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    found = sorted(channel(a.channel).items(), key=lambda kv: -kv[1]["views"])
    (OUT / f"{a.channel.strip('@')}.json").write_text(json.dumps(dict(found), indent=1, ensure_ascii=False), encoding="utf-8")
    v = [x["views"] for _, x in found]
    print(f"{len(v)} Shorts, median {v[len(v) // 2] / 1e3:.0f}k, {sum(x >= 1e7 for x in v)} over 10M")
    for vid, x in found[:40]:
        print(f"{x['views'] / 1e6:6.1f}M {vid} {x['title']}")
    if a.read:
        pick = found[:a.read] + found[-8:]
        with ThreadPoolExecutor(6) as ex:
            for (vid, x), text in zip(pick, ex.map(lambda f: caption(f[0]), pick)):
                print(f"\n## {x['views'] / 1e6:.2f}M {vid} {x['title']}\n{text}")


if __name__ == "__main__":
    main()
