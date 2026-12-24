"""Cuts the approved seconds of the raw footage into small ready-to-use vertical clips, so the daily run needs no raw video.

  python tools/background-maker/cut_clips.py          -> public/bg-parkour/clips/<video>-<second>.mp4 + clips.json

Only stretches with something to see are kept (index.py's `v`). Clips go to the GitHub release `backgrounds`; clips.json is in
git. A clip that is already there is kept; clips of stretches that are no longer approved are deleted.
"""
from __future__ import annotations

import json
import subprocess
import sys
import tomllib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from index import passes  # noqa: E402


def stretches(index: dict, cfg: dict) -> dict[str, list[tuple[int, int]]]:
    """video -> [(first second, one past the last)]: approved by a person, passing the numbers, and worth looking at."""
    out = {}
    for vid, secs in index.items():
        use = cfg["use"].get(vid, [])          # the stretches a person approved; not listed = never used
        part = [next((i for i, (a, b) in enumerate(use) if a <= s < b), None) for s in range(len(secs))]
        good = [p is not None and passes(x, cfg) and x.get("v", 0) >= cfg["min_sheet_view"] - 12 for p, x in zip(part, secs)]
        runs, start = [], None
        for s, ok in enumerate(good + [False]):
            if ok and start is None:
                start = s
            elif start is not None and (not ok or part[s] != part[start]):
                if s - start >= cfg["min_cut"] + 1 and max(x["v"] for x in secs[start:s]) >= cfg["min_sheet_view"]:
                    runs.append((start, s))
                start = s if ok else None
        if runs:
            out[vid] = runs
    return out


def source(vid: str, a: int, b: int, raw: Path, old: dict, clips: Path) -> tuple[Path, int]:
    """Where to cut seconds a-b from: the raw video, or when that is deleted a clip that holds them. (file, start in it)"""
    if raw.is_file():
        return raw, a
    for name, (v, x, y) in old.items():
        if v == vid and x <= a and b <= y and (clips / name).is_file():
            return clips / name, a - x
    sys.exit(f"{vid} {a}-{b}: the raw video is deleted and no clip holds these seconds: fetch.py --videos --again {vid}")


def main() -> None:
    cfg = tomllib.loads((HERE / "config.toml").read_text(encoding="utf-8"))
    raw, idx, src, clips, book = ((HERE / cfg[k]).resolve() for k in ("raw_dir", "index", "sources", "clips_dir", "clips"))
    clips.mkdir(parents=True, exist_ok=True)
    index, sources = (json.loads(p.read_text(encoding="utf-8")) for p in (idx, src))
    plan = stretches(index, cfg)
    want = {f"{v}-{a}.mp4": (v, a, b) for v, runs in plan.items() for a, b in runs}
    old = json.loads(book.read_text(encoding="utf-8")) if book.is_file() else {}

    def cut(job: tuple[str, tuple[str, int, int]]) -> str:
        name, (vid, a, b) = job
        out = clips / name
        if out.is_file() and old.get(name) == [vid, a, b]:
            return ""
        tmp = out.with_suffix(".new")
        path, at = source(vid, a, b, raw / (sources[vid]["file"] or "-"), old, clips)
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", str(at), "-i", str(path), "-t", str(b - a), "-an", "-vf",
                        f"fps={cfg['fps']},scale=-2:{cfg['height']}:flags=lanczos,crop={cfg['width']}:{cfg['height']},setsar=1,format=yuv420p",
                        *cfg["clip_encoder"], "-g", str(cfg["fps"]), "-f", "mp4", str(tmp)], check=True)
        return f"{name} {b - a} s {tmp.stat().st_size / 1e6:.0f} MB"
    with ThreadPoolExecutor(3) as pool:
        for i, msg in enumerate(pool.map(cut, want.items()), 1):
            if msg:
                print(f"[{i}/{len(want)}] {msg}", flush=True)
    # only now: an old clip with the same name may have been the source of several new ones (2026-12-24)
    for f in clips.glob("*.new"):
        f.replace(f.with_suffix(".mp4"))
    for f in clips.glob("*.mp4"):
        if f.name not in want:
            f.unlink()
    book.write_text(json.dumps({n: list(w) for n, w in want.items()}, indent=0) + "\n", encoding="utf-8")
    size = sum(f.stat().st_size for f in clips.glob("*.mp4")) / 1e9
    print(f"{len(want)} clips, {sum(b - a for _, a, b in want.values()) / 60:.1f} min, {size:.2f} GB")


if __name__ == "__main__":
    main()
