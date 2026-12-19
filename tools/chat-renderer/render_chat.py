"""Draws the chat panel as transparent PNGs, timed to the voice.

  python tools/chat-renderer/render_chat.py stories/duck     -> work/duck/chat/*.png, chat.ffconcat, pops.json

Each sentence of a line is its own bubble and appears when it is said. A full page starts again from its last two
bubbles, and a new chat resets the panel with the new contact's name.
"""
from __future__ import annotations

import json
import re
import sys
import tomllib
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SS = 2                      # drawn at twice the size, then halved: smooth edges
EMOJI = re.compile("[\U0001F000-\U0001FAFF☀-➿⬀-⯿]")
AVATARS = ["#FF6A4D", "#3DB8A5", "#F2B33D", "#7D6BF2", "#E05C9B", "#4C9BE8"]


class Pen:
    def __init__(self, cfg: dict):
        def font(names: list[str]) -> str:
            for n in names:
                p = (HERE / n) if not Path(n).is_absolute() else Path(n)
                if p.is_file():
                    return str(p)
            sys.exit(f"no font found: {names}")
        self.text, self.emoji = font(cfg["text_fonts"]), font(cfg["emoji_fonts"])
        self.cache: dict = {}

    def f(self, kind: str, size: int):
        return self.cache.setdefault((kind, size), ImageFont.truetype(self.text if kind == "t" else self.emoji, size))

    def runs(self, s: str):
        s = s.replace("️", "")
        return [("e" if EMOJI.match(p) else "t", p) for p in re.split(f"({EMOJI.pattern})", s) if p]

    def width(self, s: str, size: int) -> float:
        return sum(self.f(k, size).getlength(p) for k, p in self.runs(s))

    def draw(self, d: ImageDraw.ImageDraw, xy: tuple[float, float], s: str, size: int, fill: str) -> None:
        x, y = xy
        for k, p in self.runs(s):
            d.text((x, y + size), p, font=self.f(k, size), fill=fill, anchor="ls", embedded_color=k == "e")
            x += self.f(k, size).getlength(p)


def wrap(pen: Pen, text: str, size: int, limit: float) -> list[str]:
    lines, cur = [], ""
    for w in text.split():
        if cur and pen.width(f"{cur} {w}", size) > limit:
            lines.append(cur)
            cur = w
        else:
            cur = f"{cur} {w}".strip()
    return lines + [cur]


def text_bubble(pen: Pen, text: str, side: str, b: dict) -> Image.Image:
    size, px, py = b["font_size"] * SS, b["pad_x"] * SS, b["pad_y"] * SS
    rows = wrap(pen, text, size, b["max_w"] * SS - 2 * px)
    step = size + b["line_gap"] * SS
    w = int(max(pen.width(r, size) for r in rows) + 2 * px)
    h = int(step * len(rows) - b["line_gap"] * SS + 2 * py + size * 0.14)
    img = Image.new("RGBA", (w, h))
    d = ImageDraw.Draw(img)
    r = min(b["radius"] * SS, h // 2)
    d.rounded_rectangle((0, 0, w - 1, h - 1), r, fill=b[f"{side}_color"])
    corner = (w - r, h - r, w - 1, h - 1) if side == "me" else (0, h - r, r, h - 1)      # the speaker's own corner is square
    d.rounded_rectangle(corner, 8 * SS, fill=b[f"{side}_color"])
    for i, row in enumerate(rows):
        pen.draw(d, (px, py + i * step - size * 0.08), row, size, b[f"{side}_text"])
    return img


def image_bubble(pen: Pen, path: Path, b: dict) -> Image.Image:
    w = b["image_w"] * SS
    if path.is_file():
        pic = Image.open(path).convert("RGB")
        h = int(min(w * 1.1, w * pic.height / pic.width))
        pic = ImageOps.fit(pic, (w, h), Image.LANCZOS)
    else:                                              # a stand-in until the real picture is in stories/<name>/images
        h = int(w * 0.8)
        pic = Image.new("RGB", (w, h), "#5A5078")
        d = ImageDraw.Draw(pic)
        for i, row in enumerate(["IMAGE GOES HERE", path.name]):
            s = 32 * SS
            pen.draw(d, ((w - pen.width(row, s)) / 2, h / 2 - s * 1.2 + i * s * 1.5), row, s, "white")
        print(f"  no picture yet: {path.name}")
    mask = Image.new("L", pic.size)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, w - 1, h - 1), b["radius"] * SS, fill=255)
    out = Image.new("RGBA", pic.size)
    out.paste(pic, (0, 0), mask)
    ImageDraw.Draw(out).rounded_rectangle((1, 1, w - 2, h - 2), b["radius"] * SS, outline="#6B6E78", width=2 * SS)   # dark photos melt into the panel
    return out


def events(tl: dict) -> list[dict]:
    """One per bubble: {t, chat, side, text | image}. Sentences of a line share its time by word count."""
    out = []
    for n, ln in enumerate(tl["lines"]):
        if ln["image"] and not ln["image_after"]:
            out.append({"t": ln["start"], "chat": ln["chat"], "line": n, "side": ln["side"], "image": ln["image"]})
        # "Son. Pack a bag." stays together; only longer lines are split
        parts = re.findall(r"[^.!?]+[.!?]+", ln["text"]) if len(ln["text"].split()) > 7 else [ln["text"]]
        total, t = sum(len(p.split()) for p in parts), ln["start"]
        for k, p in enumerate(parts):
            out.append({"t": round(t, 3), "chat": ln["chat"], "line": n, "side": ln["side"], "text": p.strip(),
                        "boom": bool(ln.get("boom")) and k == len(parts) - 1, "end": ln.get("said_end", ln["end"])})
            t += (ln["end"] - ln["start"]) * len(p.split()) / total
        if ln["image"] and ln["image_after"]:
            out.append({"t": round(ln["end"] - 0.15, 3), "chat": ln["chat"], "line": n, "side": ln["side"], "image": ln["image"]})
    return out


def main() -> None:
    folder = Path(sys.argv[1]).resolve()
    work = ROOT / "work" / folder.name
    cfg = tomllib.loads((HERE / "config.toml").read_text(encoding="utf-8"))
    tl = json.loads((work / "timeline.json").read_text(encoding="utf-8"))
    pn, b, pen = cfg["panel"], cfg["bubble"], Pen(cfg)
    out = work / "chat"
    out.mkdir(parents=True, exist_ok=True)
    for f in out.glob("*.png"):
        f.unlink()
    top, full_h = pn["y"], pn["y"] + pn["header_h"] + pn["max_body"] + 20

    evs = events(tl)
    first_line = sum(1 for e in evs if e["t"] < tl["lines"][0]["end"])
    for e in evs:
        e["img"] = image_bubble(pen, folder / "images" / e["image"], b) if "image" in e else text_bubble(pen, e["text"], e["side"], b)

    def panel(chat: int, shown: list[dict], pop: float) -> Image.Image:
        """The panel with these bubbles; the newest one at `pop` of its size."""
        img = Image.new("RGBA", (cfg["width"] * SS, full_h * SS))
        d = ImageDraw.Draw(img)
        x0, y0, x1 = pn["x"] * SS, top * SS, (pn["x"] + pn["w"]) * SS
        body = sum(e["img"].height + b["gap"] * SS for e in shown) - b["gap"] * SS + 2 * pn["pad"] * SS if shown else 0
        y1, r, hh = y0 + pn["header_h"] * SS + body, pn["radius"] * SS, pn["header_h"] * SS
        d.rounded_rectangle((x0, y0, x1, y1), r, fill=pn["color"])
        d.rounded_rectangle((x0, y0, x1, y0 + hh), r, fill=pn["header_color"], corners=(True, True, not shown, not shown))
        name = tl["chats"][chat]
        cy, av = y0 + hh // 2, 42 * SS
        color = AVATARS[sum(map(ord, EMOJI.sub("", name).strip("️ "))) % len(AVATARS)]
        d.ellipse((x0 + 34 * SS, cy - av, x0 + 34 * SS + 2 * av, cy + av), fill=color)
        s = 46 * SS
        d.text((x0 + 34 * SS + av, cy), name[0].upper(), font=pen.f("t", s), fill="white", anchor="mm")
        pen.draw(d, (x0 + 144 * SS, cy - 48 * SS), name, 43 * SS, "white")
        d.ellipse((x0 + 146 * SS, cy + 17 * SS, x0 + 160 * SS, cy + 31 * SS), fill="#4BD37B")
        pen.draw(d, (x0 + 170 * SS, cy + 6 * SS), "online", 28 * SS, "#A4A7B0")
        for i in range(3):
            d.ellipse((x1 - 52 * SS, cy - 22 * SS + i * 18 * SS, x1 - 43 * SS, cy - 13 * SS + i * 18 * SS), fill="#A4A7B0")
        y = y0 + hh + pn["pad"] * SS
        for i, e in enumerate(shown):
            im = e["img"]
            last = i == len(shown) - 1 and pop < 1
            x = x1 - pn["pad"] * SS - im.width if e["side"] == "me" else x0 + pn["pad"] * SS
            if last:
                small = im.resize((max(1, int(im.width * pop)), max(1, int(im.height * pop))), Image.BILINEAR)
                img.alpha_composite(small, (x + (im.width - small.width if e["side"] == "me" else 0), y + im.height - small.height))
            else:
                img.alpha_composite(im, (x, y))
            y += im.height + b["gap"] * SS
        return img.resize((cfg["width"], full_h), Image.LANCZOS)

    frames: list[tuple[str, float]] = []      # (file, seconds on screen)
    shown: list[dict] = []
    n = 0
    end = tl["seconds"]
    for i, e in enumerate(evs):
        if i < first_line - 1:                # frame 0 is the hook: the whole first line is already there
            shown.append(e)
            continue
        height = sum(x["img"].height + b["gap"] * SS for x in shown) + e["img"].height + 2 * pn["pad"] * SS
        if shown and shown[-1]["chat"] != e["chat"]:
            shown = []
        elif shown and height > pn["max_body"] * SS:
            last = shown[-cfg["bubble"]["keep"]:]         # a question stays next to its answer
            same = [x for x in shown if x["line"] == e["line"]]          # a picture stays until its whole line is said
            fits = sum(x["img"].height + b["gap"] * SS for x in same) + e["img"].height + 2 * pn["pad"] * SS <= pn["max_body"] * SS
            shown = same if len(same) > len(last) and fits else last
        shown.append(e)
        until = evs[i + 1]["t"] if i + 1 < len(evs) else end
        start = 0.0 if i == first_line - 1 else e["t"]
        left = until - start
        steps = [] if i == first_line - 1 else [0.55 + 0.45 * (1 - (1 - (k + 1) / b["pop_frames"]) ** 3) for k in range(b["pop_frames"] - 1)]
        for pop in steps:
            if left <= 2 / cfg["fps"]:
                break
            panel(e["chat"], shown, pop).save(out / f"{n:04d}.png", compress_level=1)
            frames.append((f"{n:04d}.png", 1 / cfg["fps"]))
            n, left = n + 1, left - 1 / cfg["fps"]
        panel(e["chat"], shown, 1.0).save(out / f"{n:04d}.png", compress_level=1)
        frames.append((f"{n:04d}.png", max(left, 1 / cfg["fps"])))
        n += 1
    lines = ["ffconcat version 1.0"] + [x for f, s in frames for x in (f"file {f}", f"duration {s:.5f}")] + [f"file {frames[-1][0]}"]
    (out / "chat.ffconcat").write_text("\n".join(lines) + "\n", encoding="utf-8")
    switches = [e["t"] for a, e in zip(evs, evs[1:]) if a["chat"] != e["chat"]]
    (work / "pops.json").write_text(json.dumps({
        "pops": [{"t": e["t"], "side": e["side"], "image": "image" in e, "boom": e.get("boom", False), "end": e.get("end")} for e in evs[max(1, first_line):]], "switches": switches}), encoding="utf-8")
    print(f"{len(evs)} bubbles, {len(frames)} pictures, panel up to {full_h} px")


if __name__ == "__main__":
    main()
