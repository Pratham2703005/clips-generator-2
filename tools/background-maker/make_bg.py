"""A background of random 2-4 s cuts, each from a random video at a random point of its approved seconds.

  python tools/background-maker/make_bg.py work/001-porsche 81.5        -> work/001-porsche/bg.mp4 + bg.json (cuts and credits)

The same video twice in a row only when nothing else fits, no overlap inside one Short, and cuts of the last Shorts are avoided (history.json). The footage is
ready-made clips (cut_clips.py), downloaded from the GitHub release when they are not on this machine.
"""
from __future__ import annotations

import json
import math
import random
import subprocess
import sys
import time
import tomllib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent


def view(index: dict, cut: tuple[str, float, float]) -> float:
    """How much there is to see below the chat in a cut (index.py --low): its average, pulled down by its worst second."""
    v = [s.get("low", 0) for s in index[cut[0]][int(cut[1]):max(int(cut[1]) + 1, math.ceil(cut[2]))]]
    return 0.7 * sum(v) / len(v) + 0.3 * min(v)


def pick_cuts(runs: dict, total: float, cfg: dict, old: list[tuple[str, float, float]], rng: random.Random, index: dict) -> list[tuple[str, float, float]]:
    cuts, left, last = [], total, None
    when: dict[str, list] = {}
    for n, (v, s, e) in enumerate(old):
        when.setdefault(v, []).append((n, s, e))
    while left > 0.01:
        want = min(left, rng.uniform(cfg["min_cut"], cfg["max_cut"]))
        if 0 < left - want < cfg["min_cut"]:            # never leave a sliver for the last cut
            want = left if left <= cfg["max_cut"] else left - cfg["min_cut"]
        found, seen_before, dull = [], [], []
        hit = lambda seen, gap, v, at: any(x == v and at < e + gap and s < at + want + gap for x, s, e in seen)  # noqa: E731,B023
        others = [v for v in runs if v != last] or list(runs)
        for attempt in range(800):                       # several cuts that fit, then the one with the most to see
            if attempt == 400 and (found or seen_before or dull):
                break
            # a kind with one long and one short video (ski) runs out of the short one: then the long one follows itself
            vid = rng.choice(others if attempt < 400 else list(runs))
            fits = [(a, b) for a, b in runs[vid] if b - a >= want]
            if not fits:
                continue
            a, b = rng.choices(fits, [b - a for a, b in fits])[0]
            at = rng.uniform(a, b - want)
            if hit(cuts, 0.5, vid, at):
                continue
            cut = (vid, round(at, 2), round(at + want, 2))
            if hit(old, cfg["avoid_gap"], vid, at):
                seen_before.append(cut)
                continue
            if view(index, cut) < cfg["min_view"]:
                dull.append(cut)
                continue
            found.append(cut)
            if len(found) >= (cfg["best_of"] * 6 if not cuts else cfg["best_of"]):      # the opening cut matters most
                break
        # nothing new worth looking at: a good cut from an older Short beats a floor nobody has seen
        pool = found or [c for c in seen_before if view(index, c) >= cfg["min_view"]] or dull or seen_before
        if not pool:
            raise ValueError("not enough approved footage for this length")
        # `old` is in the order of the Shorts: among shots seen before, the one that was seen longest ago
        last_seen = lambda c: max((n for n, s, e in when.get(c[0], []) if s < c[2] and c[1] < e), default=-1)  # noqa: E731
        if pool is not found and pool is not dull:
            pool = sorted(pool, key=last_seen)[:1 if cuts else max(1, len(pool) // 3)]      # the opening shot still has to be a good one
        best = max(pool, key=lambda c: view(index, c))
        cuts.append(best)
        last, left = best[0], left - want
    return cuts


def one_kind(runs: dict, history: list[dict], cfg: dict) -> tuple[str, dict]:
    """Keep the videos of one kind (coaster, street): the one whose approved seconds were used least in the last Shorts."""
    kind = {v: k for k, vids in cfg.get("kinds", {}).items() for v in vids}
    have, used = {}, {}
    for v, r in runs.items():
        k = kind.get(v, "street")
        have[k] = have.get(k, 0) + sum(b - a for a, b in r)
    for h in history[-cfg["avoid_last"]:]:
        for v, a, b in h["cuts"]:
            k = kind.get(v, "street")
            used[k] = used.get(k, 0) + b - a
    have = {k: s for k, s in have.items() if k in cfg.get("use_kinds", have)} or have
    best = min(have, key=lambda k: used.get(k, 0) / have[k])
    return best, {v: r for v, r in runs.items() if kind.get(v, "street") == best}


def choose(runs: dict, total: float, cfg: dict, history: list[dict], rng: random.Random, index: dict) -> tuple[str, list]:
    """The kind and the cuts of this Short. A kind too small for the length must not cost the day: then all footage is used."""
    old = [tuple(c) for h in history[-cfg["avoid_last"]:] for c in h["cuts"]]
    kind, some = one_kind(runs, history, cfg)
    try:
        return kind, pick_cuts(some, total, cfg, old, rng, index)
    except ValueError:
        return f"mixed ({kind} is too short)", pick_cuts(runs, total, cfg, old, rng, index)


def fetch(names: list[str], folder: Path, release: str) -> None:
    """Clips that are not here come from the GitHub release (`gh` is signed in on the runner)."""
    missing = [n for n in dict.fromkeys(names) if not (folder / n).is_file()]
    if not missing:
        return
    folder.mkdir(parents=True, exist_ok=True)
    print(f"downloading {len(missing)} clips", flush=True)

    def get(name: str) -> None:
        for attempt in range(3):
            r = subprocess.run(["gh", "release", "download", release, "-p", name, "-D", str(folder), "--clobber"], capture_output=True, text=True)
            if r.returncode == 0:
                return
            time.sleep(5 * (attempt + 1))
        sys.exit(f"the clip {name} is not here and not in the release {release!r}: {r.stderr.strip()[-200:]}")
    with ThreadPoolExecutor(6) as pool:
        list(pool.map(get, missing))


def clip_of(clips: dict, cut: tuple[str, float, float]) -> tuple[str, float]:
    """The clip that holds a cut, and where in it the cut starts."""
    name, start = next((n, a) for n, (v, a, b) in clips.items() if v == cut[0] and a <= cut[1] and cut[2] <= b)
    return name, cut[1] - start


def render_cut(n: int, cut: tuple[str, float, float], src: Path, at: float, out: Path, cfg: dict) -> Path:
    part = out / f"cut{n:02d}.mp4"
    frames = round((cut[2] - cut[1]) * cfg["fps"])
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{at:.2f}", "-i", str(src), "-an", "-vf", f"fps={cfg['fps']},setsar=1,format=yuv420p",
                    "-frames:v", str(frames), "-c:v", "libx264", "-preset", "veryfast", "-crf", str(cfg["crf"]), str(part)], check=True)
    return part


def main() -> None:
    work, total = Path(sys.argv[1]).resolve(), float(sys.argv[2])
    cfg = tomllib.loads((HERE / "config.toml").read_text(encoding="utf-8"))
    folder, book, idx, src, hist = ((HERE / cfg[k]).resolve() for k in ("clips_dir", "clips", "index", "sources", "history"))
    index, clips = (json.loads(p.read_text(encoding="utf-8")) for p in (idx, book))
    runs: dict[str, list] = {}
    for v, a, b in clips.values():
        runs.setdefault(v, []).append((a, b))
    print(f"approved: {sum(b - a for r in runs.values() for a, b in r) / 60:.1f} min in {len(runs)} videos")
    history = json.loads(hist.read_text(encoding="utf-8")) if hist.is_file() else []
    history = [h for h in history if h["story"] != work.name]
    try:
        kind, cuts = choose(runs, total, cfg, history, random.Random(), index)
    except ValueError as e:
        sys.exit(str(e))
    print(f"this one: {kind}")
    tmp = work / "cuts"
    tmp.mkdir(parents=True, exist_ok=True)
    for f in tmp.glob("*"):
        f.unlink()
    sources = json.loads(src.read_text(encoding="utf-8"))
    where = [clip_of(clips, c) for c in cuts]
    fetch([n for n, _ in where], folder, cfg["release"])
    with ThreadPoolExecutor(4) as pool:
        parts = list(pool.map(lambda x: render_cut(x[0], x[1], folder / where[x[0]][0], where[x[0]][1], tmp, cfg), enumerate(cuts)))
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
