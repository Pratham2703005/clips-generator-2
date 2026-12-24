"""Measures the footage second by second (brightness, motion, black bars) and draws contact sheets to review by eye.
Run once after new footage arrives; videos already measured are kept.

  python tools/background-maker/index.py            # measure + sheets of the seconds that passed
  python tools/background-maker/index.py --low      # after cut_clips.py: how good every clip looks below the chat (make_bg needs it)
"""
from __future__ import annotations

import json
import subprocess
import sys
import tomllib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent
FAST = ["-hwaccel", "d3d11va"] if sys.platform == "win32" else []     # half the time; "auto" was slower than none
W, H, PER_S = 90, 160, 4     # a small vertical crop, 4 frames a second
LOW = 80                     # the chat covers about the upper half


def crop_frames(path: Path) -> np.ndarray:
    r = subprocess.run(["ffmpeg", "-v", "error", *FAST, "-i", str(path), "-an", "-vf", f"fps={PER_S},scale=-2:{H},crop={W}:{H}",
                        "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True, check=True)
    return np.frombuffer(r.stdout, np.uint8).reshape(-1, H, W, 3)


def low(f: np.ndarray) -> float:
    """What a viewer sees of a second: the part below the chat, its contrast and colour, less when it is dark (2026-12-24: whole-frame
    numbers praised a bright sky behind the chat and opened a Short on a black hedge). f: frames of one second."""
    c = f[:, LOW:].mean(axis=0)
    h = c.shape[0] // 4 * 4
    big = c[:h, :90].reshape(4, h // 4, 5, W // 5, 3).mean(axis=(1, 3))
    view = big.mean(axis=2).std() + 0.7 * (big.max(axis=2) - big.min(axis=2)).mean() + 0.5 * np.abs(np.diff(c.mean(axis=2), axis=1)).mean() * 4
    return round(float(view * min(1, c.mean() / 85)), 1)


def score_clips(index: dict, clips: dict, folder: Path, save) -> None:
    def one(item):
        name, (vid, a, b) = item
        f = crop_frames(folder / name)
        return vid, a, [low(f[s * PER_S:(s + 1) * PER_S]) for s in range(min(b - a, len(f) // PER_S))]
    todo = [(n, c) for n, c in clips.items() if any("low" not in index[c[0]][s] for s in range(c[1], c[2]))]
    with ThreadPoolExecutor(4) as pool:
        for vid, a, values in pool.map(one, todo):
            for s, x in enumerate(values, a):
                index[vid][s]["low"] = x
    save()
    print(f"{len(todo)} clips scored")


def measure(path: Path) -> tuple[list[dict], list[Image.Image]]:
    f = crop_frames(path)
    grey = f.mean(axis=3)
    secs, thumbs = [], []
    for s in range(len(f) // PER_S):
        g = grey[s * PER_S:(s + 1) * PER_S]
        # v: is there a view (sky, walls, depth) or only ground? Contrast between big areas, plus colour (2026-12-23: many
        # cuts were a brown floor and a knee)
        c = f[s * PER_S:(s + 1) * PER_S].mean(axis=0)
        big = c[:, :90].reshape(8, H // 8, 5, W // 5, 3).mean(axis=(1, 3))
        view = float(big.mean(axis=2).std() + 0.7 * (big.max(axis=2) - big.min(axis=2)).mean())
        secs.append({"v": round(view, 1), "b": round(float(g.mean()), 1), "m": round(float(np.abs(np.diff(g, axis=0)).mean()), 1),
                     "k": round(float((g[0].max(axis=1) < 14).mean()), 3)})
        thumbs.append(Image.fromarray(f[s * PER_S]))
    return secs, thumbs


def passes(x: dict, cfg: dict) -> bool:
    return (cfg["min_brightness"] <= x["b"] <= cfg["max_brightness"] and x["m"] >= cfg["min_motion"]
            and x["k"] <= cfg["max_black_rows"])


def sheet(name: str, secs: list[dict], thumbs: list[Image.Image], cfg: dict, out: Path, cols: int = 24) -> None:
    """One thumbnail a second; seconds that failed the numbers are dimmed."""
    rows = -(-len(thumbs) // cols)
    img = Image.new("RGB", (cols * W, rows * H + 18), "black")
    d = ImageDraw.Draw(img)
    d.text((4, 3), name, fill="white")
    for i, t in enumerate(thumbs):
        ok = passes(secs[i], cfg)
        x, y = i % cols * W, i // cols * H + 18
        img.paste(t if ok else Image.eval(t, lambda v: v // 5), (x, y))
        d.rectangle((x, y, x + 24, y + 11), fill="black")
        d.text((x + 2, y), str(i), fill="yellow" if ok else "red")
    img.save(out / f"{name}.jpg", quality=80)


def main() -> None:
    cfg = tomllib.loads((HERE / "config.toml").read_text(encoding="utf-8"))
    raw, idx, sheets = ((HERE / cfg[k]).resolve() for k in ("raw_dir", "index", "sheets_dir"))
    sheets.mkdir(parents=True, exist_ok=True)
    index = json.loads(idx.read_text(encoding="utf-8")) if idx.is_file() else {}
    raw.mkdir(parents=True, exist_ok=True)
    todo = [p for p in sorted(raw.iterdir()) if p.suffix in (".mp4", ".webm", ".mkv")      # not a half-downloaded .part
            and p.stem not in index]

    def save() -> None:
        idx.write_text("{\n" + ",\n".join(f"{json.dumps(k)}: {json.dumps(v, separators=(',', ':'))}" for k, v in index.items()) + "\n}\n",
                       encoding="utf-8")

    if "--low" in sys.argv:
        score_clips(index, json.loads((HERE / cfg["clips"]).read_text(encoding="utf-8")), (HERE / cfg["clips_dir"]).resolve(), save)
        return

    def one(p: Path):
        return p, *measure(p)
    with ThreadPoolExecutor(2) as pool:
        for n, (p, secs, thumbs) in enumerate(pool.map(one, todo), 1):
            index[p.stem] = secs
            sheet(p.stem, secs, thumbs, cfg, sheets)
            save()
            print(f"[{n}/{len(todo)}] {p.stem}: {sum(passes(x, cfg) for x in secs)}/{len(secs)} s pass", flush=True)
    ok = sum(passes(x, cfg) for v in index.values() for x in v)
    print(f"{ok} of {sum(len(v) for v in index.values())} seconds pass the numbers ({ok / 60:.0f} min)")


if __name__ == "__main__":
    main()
