"""Makes a story picture that looks like a quick phone snap, free: FLUX.1 [schnell] (Apache-2.0, outputs free to use)
through its public Hugging Face Space, no key or account. The credit goes to images/sources.json like found pictures.

  python tools/image-maker/make_image.py stories/<name> <file.jpg> "<what is in the photo>" [seed]

Why (user, 2026-12-05): the pictures must look as if someone just took them on their phone and sent them; stock and
museum photos from Commons/Openverse ("disco", "trophy") looked wrong. Things and pets only, never real people's faces.
"""

from __future__ import annotations

import json
import re
import shutil
import socket
import subprocess
import sys
from pathlib import Path

SPACE = "black-forest-labs/FLUX.1-schnell"
# Added to every prompt: what makes it read as a photo someone just sent, not an ad. "No text": AI models garble
# writing (2026-12-07: the cake's note came out "DRITH EAT"), so a story must never need words inside a picture.
STYLE = ("Amateur iPhone photo, taken quickly and handheld, slightly tilted, ordinary unstaged home, real indoor light, "
         "mild phone camera noise, a bit of clutter, no people, no faces, no text, no writing, no letters")
WORDS = re.compile(r"\b(reading|says|saying|written|writing|labeled|labelled|text)\b|\"[^\"]+\"|'[A-Z][^']+'", re.I)


def ipv4_only() -> None:
    """IPv6 hangs on this PC (2026-12-02): the Space call never returned until IPv4 was forced."""
    g = socket.getaddrinfo
    socket.getaddrinfo = lambda h, p, f=0, *a, **k: g(h, p, socket.AF_INET, *a, **k)


def main() -> None:
    folder, name, what = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
    seed = int(sys.argv[4]) if len(sys.argv) > 4 else 7
    if m := WORDS.search(what):
        sys.exit(f"{name}: the prompt asks for words in the picture ({m.group(0)!r}); AI pictures garble text, "
                 "rewrite the line so the picture needs none")
    ipv4_only()
    from gradio_client import Client                   # pip install gradio_client
    prompt = f"{what}. {STYLE}"
    webp = Client(SPACE, verbose=False).predict(prompt=prompt, seed=seed, randomize_seed=False, width=768, height=1024,
                                                num_inference_steps=4, api_name="/infer")[0]
    out = folder / "images" / name
    out.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", webp, "-q:v", "2", str(out)], check=True)
    shutil.rmtree(Path(webp).parent, ignore_errors=True)
    src = out.parent / "sources.json"
    rec = json.loads(src.read_text(encoding="utf-8")) if src.is_file() else {}
    rec[name] = {"title": "AI-generated photo", "creator": "FLUX.1 [schnell]", "license": "Apache-2.0", "license_version": "",
                 "foreign_landing_url": "https://huggingface.co/black-forest-labs/FLUX.1-schnell", "source": "ai",
                 "prompt": prompt, "seed": seed}
    src.write_text(json.dumps(rec, indent=1, ensure_ascii=False), encoding="utf-8")
    print(out)


if __name__ == "__main__":
    main()
