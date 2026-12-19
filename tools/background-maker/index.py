"""Measures the footage second by second (brightness, motion, black bars) and draws contact sheets to review by eye.
Run once after new footage arrives; videos already measured are kept.

  python tools/background-maker/index.py            # measure + sheets of the seconds that passed
"""
from __future__ import annotations

import json
import subprocess
import tomllib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent
W, H, PER_S = 90, 160, 4     # a small vertical crop, 4 frames a second


def crop_frames(path: Path) -> np.ndarray:
    r = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-an", "-vf", f"fps={PER_S},scale=-2:{H},crop={W}:{H}",
                        "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True, check=True)
    return np.frombuffer(r.stdout, np.uint8).reshape(-1, H, W, 3)


def measure(path: Path) -> tuple[list[dict], list[Image.Image]]:
    f = crop_frames(path)
    grey = f.mean(axis=3)
    secs, thumbs = [], []
    for s in range(len(f) // PER_S):
        g = grey[s * PER_S:(s + 1) * PER_S]
        secs.append({"b": round(float(g.mean()), 1), "m": round(float(np.abs(np.diff(g, axis=0)).mean()), 1),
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
    todo = [p for p in sorted(raw.iterdir()) if p.stem not in index or not (sheets / f"{p.stem}.jpg").is_file()]

    def one(p: Path):
        return p, *measure(p)
    with ThreadPoolExecutor(3) as pool:
        for n, (p, secs, thumbs) in enumerate(pool.map(one, todo), 1):
            index[p.stem] = secs
            sheet(p.stem, secs, thumbs, cfg, sheets)
            print(f"[{n}/{len(todo)}] {p.stem}: {sum(passes(x, cfg) for x in secs)}/{len(secs)} s pass", flush=True)
    idx.write_text("{\n" + ",\n".join(f"{json.dumps(k)}: {json.dumps(v, separators=(',', ':'))}" for k, v in index.items()) + "\n}\n",
                   encoding="utf-8")
    ok = sum(passes(x, cfg) for v in index.values() for x in v)
    print(f"{ok} of {sum(len(v) for v in index.values())} seconds pass the numbers ({ok / 60:.0f} min)")


if __name__ == "__main__":
    main()
