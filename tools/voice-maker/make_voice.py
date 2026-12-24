"""The story's voice track and when each line starts.

  python tools/voice-maker/make_voice.py stories/001-porsche                  -> work/001-porsche/voice.wav, timeline.json
  python tools/voice-maker/make_voice.py stories/001-porsche --again linda    another take of one character; the faster one stays
  python tools/voice-maker/make_voice.py stories/001-porsche --keep           and keep the recordings with the story: its day then
                                                                              needs no Gemini at all

Every recorded line is a file of its own (solo.py), so a re-render never spends another Gemini call. Lines kept in
stories/<name>/voice/*.flac are used before Gemini is asked.
"""
from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
import tomllib
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT), str(HERE)]
import solo  # noqa: E402
import story as st  # noqa: E402

RATE = solo.RATE
_gai = socket.getaddrinfo          # IPv6 hangs on this PC (2026-12-02)
socket.getaddrinfo = lambda h, p, f=0, *a, **k: _gai(h, p, socket.AF_INET, *a, **k)


def settings() -> dict:
    return tomllib.loads((HERE / "config.toml").read_text(encoding="utf-8"))


def api_key(cfg: dict) -> str:
    """From the environment (the cloud's secret) or this repo's .env."""
    if os.environ.get(cfg["key_env"]):
        return os.environ[cfg["key_env"]]
    env = ROOT / ".env"
    for raw in env.read_text(encoding="utf-8").splitlines() if env.is_file() else []:
        m = re.match(rf"^\s*{cfg['key_env']}\s*=\s*(.*?)\s*$", raw)
        if m and m.group(1).strip("'\""):
            return m.group(1).strip("'\"")
    sys.exit(f"no {cfg['key_env']} in the environment or in .env")


def line_pitch(x: np.ndarray) -> float | None:
    """The median pitch of 16 kHz speech in Hz (design_voice.py writes it into voices.json)."""
    o = []
    for i in range(0, len(x) - 640, 160):
        w = x[i:i + 640] * np.hanning(640)
        if np.sqrt((w ** 2).mean()) < 0.02:
            continue
        r = np.correlate(w, w, "full")[639:]
        k = 38 + int(r[38:228].argmax())
        if r[k] > 0.45 * r[0]:
            o.append(16000 / k)
    return float(np.median(o)) if len(o) > 5 else None


_whisper = None


def whisper():
    global _whisper
    if _whisper is None:
        from faster_whisper import WhisperModel
        _whisper = WhisperModel("small", device="cpu", compute_type="int8", cpu_threads=min(6, os.cpu_count() or 4))  # the defaults ran for minutes (2026-12-02)
    return _whisper


def main() -> None:
    s, cfg = st.load(Path(sys.argv[1])), settings()
    work = ROOT / "work" / s.folder.name
    work.mkdir(parents=True, exist_ok=True)
    if "--again" in sys.argv:
        cfg["again"] = [a for a in sys.argv[sys.argv.index("--again") + 1:] if not a.startswith("--")]
    book = json.loads((ROOT / "voices.json").read_text(encoding="utf-8"))
    x, lines, t = solo.build(s, book, cfg, work, lambda: api_key(cfg), whisper)
    # a touch of body and air, then even loudness: the phone-speaker version of a close microphone
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "f32le", "-ar", str(RATE), "-ac", "1", "-i", "-", "-af",
                    f"highpass=f=70,equalizer=f=220:t=q:w=1:g=1.2,equalizer=f=3400:t=q:w=1.2:g=1.8,"
                    f"acompressor=threshold=0.12:ratio=2.2:attack=8:release=120:makeup=1.3,loudnorm=I={cfg['loudness_lufs']}:TP=-1.5:LRA=11",
                    "-ar", "48000", str(work / "voice.wav")], input=x.tobytes(), check=True)
    (work / "timeline.json").write_text(json.dumps({"title": s.title, "seconds": round(t, 2), "chats": [c.contact for c in s.chats],
                                                    "lines": lines}, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"voice.wav {t:.1f} s, {s.words / t:.2f} words a second", flush=True)
    if "--keep" in sys.argv:
        print(f"{solo.keep(s, book, cfg, work)} new recordings kept in {s.folder / 'voice'}")


if __name__ == "__main__":
    main()
