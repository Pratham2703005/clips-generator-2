"""Designs a character's own voice from a written description (Gemini 3.8 voice design, works on the free key) and keeps it.

  python tools/voice-maker/design_voice.py emma wife kayla     candidates for these characters (characters.toml: `design`)
  python tools/voice-maker/design_voice.py --takes 2 emma      two candidates to choose from
  python tools/voice-maker/design_voice.py --keep emma 2       candidate 2 becomes Emma's voice for good
  python tools/voice-maker/design_voice.py --list

voices.json (repo root) holds who has which voice_... id and its measured pitch. The ids live in the project of
GEMINI_API_KEY_2, expire after a year without use, and work nowhere else. Samples: work/voices/<id>-<n>.wav.

A description is one or two sentences: age, timbre, accent, baseline delivery. Mood belongs in the script, not here.
"""
from __future__ import annotations

import argparse
import base64
import json
import subprocess
import sys
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import make_voice as mv  # noqa: E402

API = "https://generativelanguage.googleapis.com/v1beta/"
BOOK = mv.ROOT / "voices.json"
OUT = mv.ROOT / "work" / "voices"


def api(path: str, body: dict | None = None, method: str | None = None) -> dict:
    cfg = mv.tomllib.loads((HERE / "config.toml").read_text(encoding="utf-8"))
    req = urllib.request.Request(API + path, data=json.dumps(body).encode() if body else None, method=method,
                                 headers={"Content-Type": "application/json", "x-goog-api-key": mv.api_key(cfg)})
    try:
        return json.loads(urllib.request.urlopen(req, timeout=120).read() or b"{}")
    except urllib.error.HTTPError as e:
        return {"error": f"HTTP {e.code}: {e.read()[:400].decode('utf-8', 'replace')}"}


def book() -> dict:
    return json.loads(BOOK.read_text(encoding="utf-8")) if BOOK.is_file() else {}


def save(b: dict) -> None:
    BOOK.write_text(json.dumps(b, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


def pitch(wav: Path, secs: int = 25) -> float:
    x = np.frombuffer(subprocess.run(["ffmpeg", "-v", "error", "-i", str(wav), "-t", str(secs), "-f", "f32le", "-ac", "1", "-ar", "16000", "-"],
                                     capture_output=True, check=True).stdout, np.float32)
    return round(mv.line_pitch(x) or 0)


def design(cid: str, n: int, ch: dict) -> dict:
    d = api("voices", {"store": True, "voice": {"model": "gemini-3.8-flash-tts", "type": "prompted", "display_name": f"{cid} {n}",
                                                "gender": ch["gender"], "language_code": "en-US", "prompted": {"input": ch["design"]}}})
    if "error" in d:
        return {"cid": cid, "n": n, "error": d["error"]}
    wav = OUT / f"{cid}-{n}.wav"
    wav.write_bytes(base64.b64decode(d["sample_audio"]["data"]))
    return {"cid": cid, "n": n, "voice": d["id"], "hz": pitch(wav), "design": ch["design"]}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("who", nargs="*")
    p.add_argument("--takes", type=int, default=1)
    p.add_argument("--keep", nargs=2, metavar=("CHARACTER", "N"))
    p.add_argument("--list", action="store_true")
    a = p.parse_args()
    b, people = book(), mv.st.cast()
    if a.list:
        for cid, r in b.items():
            print(cid, r.get("voice"), r.get("hz"), "candidates:", sorted(r.get("tries", {})))
        return
    if a.keep:
        r = b[a.keep[0]]
        r.update({k: r["tries"][a.keep[1]][k] for k in ("voice", "hz", "design")})
        save(b)
        print("kept", a.keep[0], r["voice"], r["hz"])
        return
    OUT.mkdir(parents=True, exist_ok=True)
    jobs = []
    for cid in a.who:
        if not people.get(cid, {}).get("design"):
            sys.exit(f"{cid}: no `design` in characters.toml")
        first = max([int(k) for k in b.get(cid, {}).get("tries", {})] or [0]) + 1
        jobs += [(cid, n, people[cid]) for n in range(first, first + a.takes)]
    with ThreadPoolExecutor(5) as ex:
        for r in ex.map(lambda j: design(*j), jobs):
            if "error" in r:
                print(f"{r['cid']} {r['n']}: {r['error'][:300]}")
                continue
            e = b.setdefault(r["cid"], {"tries": {}})
            e["tries"][str(r["n"])] = {k: r[k] for k in ("voice", "hz", "design")}
            if "voice" not in e:                      # the first candidate serves until another is kept
                e.update({k: r[k] for k in ("voice", "hz", "design")})
            save(b)
            print(f"{r['cid']} {r['n']}: {r['voice']} {r['hz']} Hz")


if __name__ == "__main__":
    main()
