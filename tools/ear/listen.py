"""Hears audio for us: Gemini's normal (text) model listens and answers. It does not use the voice (TTS) quota.

  python tools/ear/listen.py "question" a.wav [b.wav ...]
"""
from __future__ import annotations

import base64
import json
import socket
import subprocess
import sys
import tomllib
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "voice-maker"))
import make_voice as mv  # noqa: E402

MODELS = ["gemini-3.5-flash", "gemini-3.6-flash", "gemini-3.5-flash-lite"]
_gai = socket.getaddrinfo          # IPv6 hangs on this PC (2026-12-02)
socket.getaddrinfo = lambda h, p, f=0, *a, **k: _gai(h, p, socket.AF_INET, *a, **k)


def ask(question: str, files: list[Path]) -> str:
    cfg = tomllib.loads((HERE.parent / "voice-maker" / "config.toml").read_text(encoding="utf-8"))
    parts: list[dict] = []
    for f in files:
        mp3 = subprocess.run(["ffmpeg", "-v", "error", "-i", str(f), "-vn", "-ac", "1", "-b:a", "96k", "-f", "mp3", "-"],
                             capture_output=True, check=True).stdout
        parts += [{"text": f"Audio file {f.name}:"}, {"inlineData": {"mimeType": "audio/mp3", "data": base64.b64encode(mp3).decode()}}]
    body = json.dumps({"contents": [{"parts": parts + [{"text": question}]}], "generationConfig": {"temperature": 0.2}}).encode()
    err = ""
    for m in MODELS:
        req = urllib.request.Request(f"https://generativelanguage.googleapis.com/v1beta/models/{m}:generateContent", data=body,
                                     headers={"Content-Type": "application/json", "x-goog-api-key": mv.api_key(cfg)})
        try:
            d = json.loads(urllib.request.urlopen(req, timeout=180).read())
            return f"[{m}]\n" + "".join(p.get("text", "") for p in d["candidates"][0]["content"]["parts"])
        except (urllib.error.HTTPError, KeyError, TimeoutError, OSError) as e:
            err += f"{m}: {e}; "
    sys.exit(err)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")          # the answer may hold any character; a Windows console is cp1252 (2026-12-23)
    print(ask(sys.argv[1], [Path(p) for p in sys.argv[2:]]))
