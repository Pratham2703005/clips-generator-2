"""Downloads the Creative Commons parkour footage (video only, no audio: the music in it has its own rights) and records
every video's licence in sources.json. Safe to re-run: a video that was already measured (index.json) is not downloaded again, since
its clips are cut and the raw file may be deleted.

  python tools/footage-fetcher/fetch.py --check     # licences only, no download
  python tools/footage-fetcher/fetch.py             # licences, then the downloads
  python tools/footage-fetcher/fetch.py --videos --again VIDEO_ID    # this one again, to cut other seconds of it
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tomllib
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
# --force-ipv4: without it yt-dlp hangs on this machine
MEASURED = HERE / "../../public/bg-parkour/index.json"
YTDLP = [sys.executable, "-m", "yt_dlp", "--force-ipv4", "--no-warnings"]


def wanted(todo: list[tuple[str, int]], seen: dict, raw: Path, measured: dict, again: list[str]) -> list[tuple[str, int]]:
    """The videos to download: new ones, and the ones asked for again."""
    here = {v for v, _ in todo if seen[v]["file"] and (raw / seen[v]["file"]).is_file()}
    return [(v, h) for v, h in todo if v not in here and (v in again or v not in measured)]


def ytdlp_json(args: list[str], timeout: int = 120) -> dict | None:
    try:
        r = subprocess.run(YTDLP + args, capture_output=True, text=True, encoding="utf-8", timeout=timeout)
        return json.loads(r.stdout) if r.stdout.strip() else None
    except (subprocess.TimeoutExpired, ValueError):
        return None


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--check", action="store_true", help="record the licences, download nothing")
    p.add_argument("--videos", action="store_true", help="only the single videos of [[videos]], not the whole channels")
    p.add_argument("--again", nargs="*", default=[], metavar="ID", help="download these again although they were measured")
    a = p.parse_args()
    cfg = tomllib.loads((HERE / "config.toml").read_text(encoding="utf-8"))
    raw, src = (HERE / cfg["raw_dir"]).resolve(), (HERE / cfg["sources"]).resolve()
    raw.mkdir(parents=True, exist_ok=True)
    seen: dict = json.loads(src.read_text(encoding="utf-8")) if src.is_file() else {}

    def save() -> None:
        src.write_text(json.dumps(seen, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    todo = []
    for ch in ([] if a.videos else cfg["channels"]) + cfg.get("videos", []):
        listing = {"entries": [{"id": v} for v in ch["ids"]]} if "ids" in ch else ytdlp_json(["--flat-playlist", "-J", ch["url"]])
        if not listing:
            print(f"{ch['url']}: could not list it", flush=True)
            continue
        ids = [e["id"] for e in listing["entries"] if e["id"] not in ch.get("skip", [])]
        for i, vid in enumerate(ids, 1):
            if vid not in seen:
                v = ytdlp_json(["--skip-download", "-J", f"https://www.youtube.com/watch?v={vid}"])
                if not v:
                    print(f"[{i}/{len(ids)}] {vid}: no answer, try again later", flush=True)
                    continue
                seen[vid] = {"title": v.get("title"), "creator": v.get("channel"), "channel_url": v.get("channel_url"),
                             "url": f"https://www.youtube.com/watch?v={vid}", "licence": v.get("license"),
                             "seconds": v.get("duration"), "checked": date.today().isoformat(), "file": None}
                save()
            ok = cfg["licence"].lower() in (seen[vid]["licence"] or "").lower()
            print(f"[{i}/{len(ids)}] {'CC ' if ok else 'NO '} {seen[vid]['seconds']:>5} s  {seen[vid]['creator']} | {seen[vid]['title'][:60]}", flush=True)
            if ok:
                todo.append((vid, ch["max_height"]))
    print(f"reusable: {len(todo)} videos, {sum(seen[v]['seconds'] or 0 for v, _ in todo) / 60:.0f} min", flush=True)
    if a.check:
        return
    def fetch(job: tuple[str, int]) -> str:
        vid, height = job
        r = subprocess.run(YTDLP + ["-q", "-f", f"bv*[height<={height}]", "--retries", "5", "-o", str(raw / "%(id)s.%(ext)s"),
                                    f"https://www.youtube.com/watch?v={vid}"], capture_output=True, text=True, encoding="utf-8")
        got = [f for f in raw.glob(f"{vid}.*") if f.suffix in (".mp4", ".webm", ".mkv")]
        if r.returncode or not got:
            return f"{vid}: failed: {r.stderr.strip()[-200:]}"
        seen[vid]["file"] = got[0].name
        return f"{got[0].name} {got[0].stat().st_size / 1e6:.0f} MB"
    new = wanted(todo, seen, raw, json.loads(MEASURED.read_text(encoding="utf-8")) if MEASURED.is_file() else {}, a.again)
    with ThreadPoolExecutor(4) as pool:
        for i, msg in enumerate(pool.map(fetch, new), 1):
            save()
            print(f"[{i}/{len(new)}] {msg}", flush=True)


if __name__ == "__main__":
    main()
