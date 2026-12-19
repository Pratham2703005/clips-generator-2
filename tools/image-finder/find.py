"""Finds a story's pictures (no key): Wikimedia Commons and Openverse, only CC0 / public domain / CC BY / CC BY-SA, at
least `MIN_W` pixels wide, with their credits kept.

  python tools/image-finder/find.py search stories/sofa sofa "sofa on staircase"     -> work/sofa/images/sofa.jpg (numbered sheet)
  python tools/image-finder/find.py pick stories/sofa sofa 3                        -> stories/sofa/images/sofa.jpg + sources.json

Pick pictures of things, not of faces: a stranger's face in a joke is unfair to them, and no licence covers that. Pick the
picture that says the line by itself (2026-12-05, user: a pink toothbrush in a holder, not one with paste on it).
"""
from __future__ import annotations

import html
import io
import json
import re
import subprocess
import sys
import urllib.parse
from pathlib import Path

from PIL import Image, ImageDraw, ImageOps

ROOT = Path(__file__).resolve().parents[2]
MIN_W = 1600
OK = re.compile(r"^(cc0|pdm|public domain|cc by( \d\.\d)?|cc by-sa( \d\.\d)?|by|by-sa)$", re.I)


def get(url: str) -> bytes:
    # curl over IPv4: IPv6 hangs on this PC
    return subprocess.run(["curl", "-4", "-s", "-L", "-m", "60", "-A", "story-image-finder/1.0 (non-commercial test)", url],
                          capture_output=True, check=True).stdout


def commons(q: str) -> list[dict]:
    api = "https://commons.wikimedia.org/w/api.php?" + urllib.parse.urlencode({
        "action": "query", "format": "json", "generator": "search", "gsrsearch": f"{q} filetype:bitmap", "gsrnamespace": 6,
        "gsrlimit": 30, "prop": "imageinfo", "iiprop": "url|size|extmetadata", "iiurlwidth": 400})
    out = []
    for p in (json.loads(get(api)).get("query", {}).get("pages", {}) or {}).values():
        ii = (p.get("imageinfo") or [{}])[0]
        md = ii.get("extmetadata", {})
        lic = md.get("LicenseShortName", {}).get("value", "")
        if not OK.match(lic.strip()) or ii.get("width", 0) < MIN_W:
            continue
        out.append({"title": p["title"].removeprefix("File:"), "creator": re.sub("<[^>]+>", "", html.unescape(md.get("Artist", {}).get("value", "unknown"))).strip(),
                    "license": lic, "license_version": "", "license_url": md.get("LicenseUrl", {}).get("value", ""),
                    "foreign_landing_url": ii.get("descriptionurl"), "url": ii.get("url"), "thumbnail": ii.get("thumburl"),
                    "width": ii.get("width"), "height": ii.get("height"), "source": "wikimedia commons"})
    return out


def openverse(q: str) -> list[dict]:
    res = json.loads(get("https://api.openverse.org/v1/images/?" + urllib.parse.urlencode(
        {"q": q, "license": "cc0,pdm,by,by-sa", "size": "large", "page_size": 30, "mature": "false"}))).get("results", [])
    return [{**{k: r.get(k) for k in ("title", "creator", "license", "license_version", "license_url", "foreign_landing_url",
                                      "url", "thumbnail", "width", "height")}, "source": r.get("source")}
            for r in res if (r.get("width") or 0) >= MIN_W]


def main() -> None:
    cmd, story, name = sys.argv[1], Path(sys.argv[2]), sys.argv[3]
    work = ROOT / "work" / story.name / "images"
    work.mkdir(parents=True, exist_ok=True)
    found = work / f"{name}.json"
    if cmd == "search":
        res = []
        for src in (commons, openverse):            # one source failing (timeouts happen) never stops the other
            for attempt in range(3):
                try:
                    res += src(sys.argv[4])
                    break
                except (subprocess.CalledProcessError, ValueError) as e:
                    print(f"  {src.__name__}: {type(e).__name__}, try {attempt + 1}")
        keep, tiles = [], []
        for r in res:
            try:
                im = Image.open(io.BytesIO(get(r["thumbnail"]))).convert("RGB")
            except Exception:  # noqa: BLE001  (a dead link: the next one)
                continue
            tile = ImageOps.fit(im, (300, 300))
            d = ImageDraw.Draw(tile)
            d.rectangle((0, 0, 140, 18), fill="black")
            d.text((4, 3), f"{len(keep)} {r['width']}px {'C' if r['source'] == 'wikimedia commons' else 'O'}", fill="yellow")
            keep.append(r)
            tiles.append(tile)
        cols = 6
        sheet = Image.new("RGB", (cols * 300, max(1, -(-len(tiles) // cols)) * 300))
        for i, tl in enumerate(tiles):
            sheet.paste(tl, (i % cols * 300, i // cols * 300))
        sheet.save(work / f"{name}.jpg", quality=82)
        found.write_text(json.dumps(keep, indent=1, ensure_ascii=False), encoding="utf-8")
        print(f"{name}: {len(keep)} pictures >= {MIN_W}px")
        return
    r = json.loads(found.read_text(encoding="utf-8"))[int(sys.argv[4])]
    im = None
    for u in [r["url"]] * 3 + [r["thumbnail"].replace("/400px-", "/1600px-") if r.get("thumbnail") else r["url"]]:
        try:                                              # Wikimedia drops connections now and then: try again
            im = Image.open(io.BytesIO(get(u))).convert("RGB")
            break
        except Exception:  # noqa: BLE001
            continue
    if im is None:
        sys.exit("could not download it")
    im.thumbnail((1600, 1600))
    out = story / "images"
    out.mkdir(parents=True, exist_ok=True)
    im.save(out / f"{name}.jpg", quality=92)
    src = out / "sources.json"
    d = json.loads(src.read_text(encoding="utf-8")) if src.is_file() else {}
    d[f"{name}.jpg"] = r
    src.write_text(json.dumps(d, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"{name}.jpg {im.size} {r['license']} by {r['creator']}")


if __name__ == "__main__":
    main()
