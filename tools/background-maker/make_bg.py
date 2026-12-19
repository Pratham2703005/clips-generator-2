"""A background of random 2-8 s cuts, each from a random video at a random point of its approved seconds.

  python tools/background-maker/make_bg.py work/duck 81.5        -> work/duck/bg.mp4 + bg.json (cuts and credits)

Never the same video twice in a row, no overlap inside one Short, and cuts of the last Shorts are avoided (history.json).
"""
from __future__ import annotations

import json
import random
import subprocess
import sys
import tomllib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from index import passes  # noqa: E402


def approved(index: dict, cfg: dict) -> dict[str, list[tuple[int, int]]]:
    """video -> [(first second, one past the last)] runs of at least min_cut + 1 good seconds."""
    out = {}
    for vid, secs in index.items():
        use = cfg["use"].get(vid, [])          # the stretches a person approved; not listed = never used
        part = [next((i for i, (a, b) in enumerate(use) if a <= s < b), None) for s in range(len(secs))]
        good = [p is not None and passes(x, cfg) for p, x in zip(part, secs)]
        runs, start = [], None
        for s, ok in enumerate(good + [False]):
            if ok and start is None:
                start = s
            elif start is not None and (not ok or part[s] != part[start]):
                if s - start >= cfg["min_cut"] + 1:
                    runs.append((start, s))
                start = s if ok else None
        if runs:
            out[vid] = runs
    return out


def pick_cuts(runs: dict, total: float, cfg: dict, old: list[tuple[str, float, float]], rng: random.Random) -> list[tuple[str, float, float]]:
    cuts, left, last = [], total, None
    while left > 0.01:
        want = min(left, rng.uniform(cfg["min_cut"], cfg["max_cut"]))
        if 0 < left - want < cfg["min_cut"]:            # never leave a sliver for the last cut
            want = left if left <= cfg["max_cut"] else left - cfg["min_cut"]
        best = None
        for attempt in range(400):
            vid = rng.choice([v for v in runs if v != last] or list(runs))
            fits = [(a, b) for a, b in runs[vid] if b - a >= want]
            if not fits:
                continue
            a, b = rng.choices(fits, [b - a for a, b in fits])[0]
            at = rng.uniform(a, b - want)
            hit = lambda seen, gap: any(v == vid and at < e + gap and s < at + want + gap for v, s, e in seen)  # noqa: E731,B023
            if hit(cuts, 0.5):
                continue
            best = (vid, round(at, 2), round(at + want, 2))
            if not hit(old, cfg["avoid_gap"]):
                break
        if not best:
            sys.exit("not enough approved footage for this length")
        cuts.append(best)
        last, left = best[0], left - want
    return cuts


def render_cut(n: int, cut: tuple[str, float, float], src: Path, out: Path, cfg: dict) -> Path:
    part = out / f"cut{n:02d}.mp4"
    frames = round((cut[2] - cut[1]) * cfg["fps"])
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", str(cut[1]), "-i", str(src), "-an", "-vf",
                    f"fps={cfg['fps']},scale=-2:{cfg['height']}:flags=lanczos,crop={cfg['width']}:{cfg['height']},setsar=1,format=yuv420p",
                    "-frames:v", str(frames), "-c:v", "libx264", "-preset", "veryfast", "-crf", str(cfg["crf"]), str(part)], check=True)
    return part


def main() -> None:
    work, total = Path(sys.argv[1]).resolve(), float(sys.argv[2])
    cfg = tomllib.loads((HERE / "config.toml").read_text(encoding="utf-8"))
    raw, idx, src, hist = ((HERE / cfg[k]).resolve() for k in ("raw_dir", "index", "sources", "history"))
    runs = approved(json.loads(idx.read_text(encoding="utf-8")), cfg)
    print(f"approved: {sum(b - a for r in runs.values() for a, b in r) / 60:.1f} min in {len(runs)} videos")
    history = json.loads(hist.read_text(encoding="utf-8")) if hist.is_file() else []
    history = [h for h in history if h["story"] != work.name]
    old = [tuple(c) for h in history[-cfg["avoid_last"]:] for c in h["cuts"]]
    cuts = pick_cuts(runs, total, cfg, old, random.Random())
    tmp = work / "cuts"
    tmp.mkdir(parents=True, exist_ok=True)
    for f in tmp.glob("*"):
        f.unlink()
    sources = json.loads(src.read_text(encoding="utf-8"))
    with ThreadPoolExecutor(4) as pool:
        parts = list(pool.map(lambda x: render_cut(x[0], x[1], raw / sources[x[1][0]]["file"], tmp, cfg), enumerate(cuts)))
    (tmp / "list.txt").write_text("".join(f"file '{p.name}'\n" for p in parts), encoding="utf-8")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(tmp / "list.txt"), "-c", "copy",
                    str(work / "bg.mp4")], check=True)
    used = [sources[v] for v in dict.fromkeys(c[0] for c in cuts)]
    credits = [f"{v['title']} by {v['creator']} ({v['url']}), CC BY, cut and cropped" for v in used]
    (work / "bg.json").write_text(json.dumps({"cuts": cuts, "credits": credits}, indent=1, ensure_ascii=False), encoding="utf-8")
    hist.write_text(json.dumps(history + [{"story": work.name, "cuts": cuts}], ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"bg.mp4: {len(cuts)} cuts from {len(used)} videos")


if __name__ == "__main__":
    main()
