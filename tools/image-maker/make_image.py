"""Makes a story's pictures on this PC: free, no key, no quota, about a minute each on the Arc GPU (stable-diffusion.cpp).

  python tools/image-maker/make_image.py stories/<name>                 every picture in images.toml that is not made yet
  python tools/image-maker/make_image.py stories/<name> pool.jpg        this one again, with new tries
  python tools/image-maker/make_image.py stories/<name> --pick pool 3   try 3 becomes pool.jpg
  python tools/image-maker/make_image.py --all                          every missing picture of every story, one try each; can be
                                                                        stopped and started again at any time
  python tools/image-maker/make_image.py --sheet 1-15                   those stories' pictures on one page (work/sheet-1-15.jpg)

stories/<name>/images.toml says what each picture shows and why it is there:

  [pool]                        -> images/pool.jpg
  shows = "A red convertible half sunk in a backyard swimming pool, front wheels under water, seen from the patio"
  snap = "day"                  how it was taken: day, flash, night, indoor, car, screenshot-free (see SNAPS)
  proof = "IN the pool"         the words of the line it proves: a picture that proves nothing is a decoration, drop it
  same = "duke"                 optional: keep the thing of another picture of this story (the same dog, the same car)

Each picture gets `tries` seeds and a numbered sheet (work/<story>/images/<name>-sheet.jpg); the first one serves until another
is picked. Rules, each from a picture that failed:
  - phone snaps, never catalogue or museum shots (user, 2026-12-05): "disco", "trophy", "dance-shoes" looked like stock
  - one clear subject, readable at thumb size in half a second: it is on screen for 2-3 s, 640 px wide
  - things, places, pets, hands; no real person, no recognisable face, no brand badge, no words in the picture
  - spell out the physics: "in the pool" gave a car floating like a toy; "the water reaches the steering wheel" sank it
  - the picture is the joke or the evidence: "THAT'S IN THE POOL" needs the pool, "nice day" needs nothing

Models (Apache-2.0, outputs are ours): FLUX.2 [klein] 4B, which also redraws a thing for `same`. Files: models/sd (klein.gguf,
flux2-vae.safetensors, qwen3-4b.gguf and sd-cli.exe), on this PC only: the daily run uses the finished pictures.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
import tomllib
import zlib
from pathlib import Path

from PIL import Image, ImageDraw, ImageOps

ROOT = Path(__file__).resolve().parents[2]
SD = ROOT / "models" / "sd"
MODELS = {
    "klein": {"file": "klein.gguf", "vae": "flux2-vae.safetensors", "steps": 4, "title": "FLUX.2 [klein] 4B",
              "url": "https://huggingface.co/black-forest-labs/FLUX.2-klein-4B"},
}
# not "sent in a chat": that drew a chat app's buttons into the corners, "smartphone camera photo" a camera app's (2026-12-24)
BASE = "Casual unedited amateur snapshot, an ordinary real place, imperfect framing, slightly crooked, natural colours, realistic textures"
SNAPS = {
    "day": "plain daylight, no filter, everything in focus as with a small lens",
    "flash": "taken at night with a harsh direct flash, dark background, hard shadows",
    "night": "taken at night under street lamps, grainy, slightly soft",
    "indoor": "warm household lamp light, a little underexposed, lived-in clutter around",
    "car": "taken through a car window or from the driver's seat, daylight",
}
WORDS = re.compile(r"\b(reading|says|saying|written|writing|labeled|labelled|text|sign that)\b|\"[^\"]+\"|'[A-Z][^']+'", re.I)
FACES = re.compile(r"\b(man|men|woman|women|girl|boy|person|people|child|kid|baby|face|selfie|portrait|celebrity)\b", re.I)
NOT = re.compile(r"\b(no|not|without|nobody|nothing|chat|app|screenshot)\b", re.I)     # "no money" draws money, "chat" draws buttons


def problems(name: str, pic: dict, script: str) -> list[str]:
    shows, out = pic.get("shows", ""), []
    if m := WORDS.search(shows):
        out.append(f"{name}: asks for words in the picture ({m.group(0)!r}); AI garbles them, let the line say it")
    if m := FACES.search(shows):
        out.append(f"{name}: asks for {m.group(0)!r}; show the thing, the place, the pet or only hands")
    if m := NOT.search(shows):
        out.append(f"{name}: says {m.group(0)!r}; describe only what is there to see")
    if pic.get("snap", "day") not in SNAPS:
        out.append(f"{name}: snap must be one of {', '.join(SNAPS)}")
    if not pic.get("proof") or pic["proof"].lower() not in script.lower():
        out.append(f"{name}: `proof` must quote the script's line this picture proves")
    if f"[img: {name}.jpg]" not in script:
        out.append(f"{name}: no line shows it")
    return out


def render(model: str, prompt: str, seed: int, out: Path, ref: Path | None, size: tuple[int, int]) -> None:
    m = MODELS[model]
    cmd = [str(SD / "sd-cli.exe"), "--diffusion-model", str(SD / m["file"]), "--vae", str(SD / m["vae"]), "--llm", str(SD / "qwen3-4b.gguf"),
           "-p", prompt, "--cfg-scale", "1.0", "--steps", str(m["steps"]), "-W", str(size[0]), "-H", str(size[1]), "-s", str(seed),
           "--diffusion-fa", "-o", str(out)]
    if ref:
        cmd += ["-r", str(ref)]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if not out.is_file():
        sys.exit(f"the picture engine failed: {(r.stdout + r.stderr)[-900:]}")


def phone(src: Path, dst: Path) -> None:
    """The last step to a phone snap: a little sensor noise and JPEG softness take the painted gloss off."""
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(src), "-vf", "eq=contrast=0.97:saturation=0.94,noise=alls=5:allf=u", "-q:v", "4", str(dst)], check=True)


def missing() -> dict[Path, list[str]]:
    """story folder -> its pictures that are not drawn yet"""
    out = {}
    for d in sorted(p.parent for p in (ROOT / "stories").glob("*/images.toml")):
        if names := [n for n in tomllib.loads((d / "images.toml").read_text(encoding="utf-8")) if not (d / "images" / f"{n}.jpg").is_file()]:
            out[d] = names
    return out


def draw_all() -> None:
    failed: dict[Path, str] = {}
    while todo := {d: n for d, n in missing().items() if d not in failed}:         # read anew each time: stories may be added meanwhile
        d, names = next(iter(todo.items()))
        print(f"{time.strftime('%H:%M')} {d.name}: {', '.join(names)} | {sum(map(len, todo.values()))} pictures left", flush=True)
        r = subprocess.run([sys.executable, __file__, str(d), "--tries", "1"], capture_output=True, text=True, encoding="utf-8", errors="replace")
        if r.returncode or d in missing():
            failed[d] = (r.stderr or r.stdout).strip()[-300:]
            print(f"  failed: {failed[d]}", flush=True)
    print("every picture is drawn" if not failed else f"not drawn: {', '.join(d.name for d in failed)}")
    sys.exit(bool(failed))


def overview(span: str) -> None:
    """Finished pictures side by side, each with the line it proves: the check only a pair of eyes can do."""
    first, last = (int(x) for x in span.split("-"))
    tiles = []
    for d in sorted(p.parent for p in (ROOT / "stories").glob("*/images.toml") if first <= int(p.parent.name[:3]) <= last):
        for name, pic in tomllib.loads((d / "images.toml").read_text(encoding="utf-8")).items():
            t = Image.new("RGB", (384, 500), "black")
            if (f := d / "images" / f"{name}.jpg").is_file():
                t.paste(ImageOps.fit(Image.open(f).convert("RGB"), (380, 443)), (0, 0))
            draw = ImageDraw.Draw(t)
            draw.text((4, 446), f"{d.name} {name}", fill="yellow", font_size=20)
            draw.text((4, 472), pic["proof"][:40], fill="white", font_size=18)
            tiles.append(t)
    if not tiles:
        sys.exit("no such stories")
    page = Image.new("RGB", (384 * 5, 500 * -(-len(tiles) // 5)))
    for i, t in enumerate(tiles):
        page.paste(t, (i % 5 * 384, i // 5 * 500))
    out = ROOT / "work" / f"sheet-{span}.jpg"
    out.parent.mkdir(exist_ok=True)
    page.save(out, quality=88)
    print(out)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("story", type=Path, nargs="?")
    p.add_argument("only", nargs="*")
    p.add_argument("--all", action="store_true")
    p.add_argument("--sheet", metavar="FROM-TO")
    p.add_argument("--pick", nargs=2, metavar=("NAME", "TRY"))
    p.add_argument("--tries", type=int, default=2)
    a = p.parse_args()
    if a.sheet:
        return overview(a.sheet)
    if a.all:
        return draw_all()
    if not a.story:
        p.error("which story?")
    plan = tomllib.loads((a.story / "images.toml").read_text(encoding="utf-8"))
    script = (a.story / "script.txt").read_text(encoding="utf-8")
    work, out = ROOT / "work" / a.story.name / "images", a.story / "images"
    work.mkdir(parents=True, exist_ok=True)
    out.mkdir(parents=True, exist_ok=True)
    src = out / "sources.json"
    rec = json.loads(src.read_text(encoding="utf-8")) if src.is_file() else {}
    if a.pick:
        name, n = a.pick
        tries = json.loads((work / f"{name}.json").read_text(encoding="utf-8"))
        phone(work / f"{name}-{n}.png", out / f"{name}.jpg")
        rec[f"{name}.jpg"] = tries[n]
        src.write_text(json.dumps(rec, indent=1, ensure_ascii=False), encoding="utf-8")
        print(f"{name}.jpg is try {n}")
        return
    if bad := [b for n, pic in plan.items() for b in problems(n, pic, script)]:
        sys.exit("\n".join(bad))
    only = {Path(o).stem for o in a.only}
    for name, pic in sorted(plan.items(), key=lambda kv: "same" in kv[1]):          # what others copy comes first
        if (only and name not in only) or (not only and (out / f"{name}.jpg").is_file()):
            continue
        model = "klein"
        prompt = f"{pic['shows']}. {BASE}, {SNAPS[pic.get('snap', 'day')]}. No people, no text, no logos."
        if "hand" in pic["shows"].lower():
            prompt = prompt.replace("No people", "No faces")
        ref = out / f"{pic['same']}.jpg" if "same" in pic else None
        log = work / f"{name}.json"
        tries = json.loads(log.read_text(encoding="utf-8")) if log.is_file() else {}
        first = max([int(k) for k in tries] or [0]) + 1
        for n in range(first, first + a.tries):
            seed = zlib.crc32(f"{a.story.name}/{name}/{n}".encode()) % 2 ** 31
            render(model, prompt, seed, work / f"{name}-{n}.png", ref, (768, 896))
            tries[str(n)] = {"title": "AI-generated photo", "creator": MODELS[model]["title"], "license": "Apache-2.0", "license_version": "",
                             "foreign_landing_url": MODELS[model]["url"], "source": "ai", "prompt": prompt, "seed": seed, "same": pic.get("same", "")}
            log.write_text(json.dumps(tries, indent=1), encoding="utf-8")
            print(f"{name}: try {n}", flush=True)
        tiles = [ImageOps.fit(Image.open(work / f"{name}-{k}.png").convert("RGB"), (384, 448)) for k in tries]
        sheet = Image.new("RGB", (384 * len(tiles), 448))
        for i, (k, t) in enumerate(zip(tries, tiles)):
            ImageDraw.Draw(t).text((8, 6), k, fill="yellow", font_size=40, stroke_width=2, stroke_fill="black")
            sheet.paste(t, (i * 384, 0))
        sheet.save(work / f"{name}-sheet.jpg", quality=85)
        phone(work / f"{name}-{first}.png", out / f"{name}.jpg")
        rec[f"{name}.jpg"] = tries[str(first)]
        src.write_text(json.dumps(rec, indent=1, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
