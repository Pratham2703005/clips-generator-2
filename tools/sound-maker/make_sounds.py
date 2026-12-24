"""Makes our own sounds and music bed from maths: no samples, so no licence and no credit.

  python tools/sound-maker/make_sounds.py     -> public/sfx/{send,receive,hit,switch}.wav, public/music/bed1.flac ... bed4.flac
"""
from __future__ import annotations

import subprocess
import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
SR = 48000
rng = np.random.default_rng(7)


def save(path: Path, x: np.ndarray, peak: float) -> None:
    x = x / np.abs(x).max() * peak
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(SR)
        w.writeframes((x * 32767).astype("<i2").tobytes())
    if path.suffix == ".flac":                                         # the long beds: half the size in git, nothing lost
        raw = path.replace(path.with_suffix(".wav"))
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(raw), "-compression_level", "12", str(path)], check=True)
        raw.unlink()


def t(s: float) -> np.ndarray:
    return np.arange(int(s * SR)) / SR


def sweep(f0: float, f1: float, s: float, fall: float) -> np.ndarray:
    f = f1 + (f0 - f1) * np.exp(-t(s) * fall)
    return np.sin(2 * np.pi * np.cumsum(f) / SR)


def lowpass(x: np.ndarray, hz: float) -> np.ndarray:
    f = np.fft.rfftfreq(len(x), 1 / SR)
    return np.fft.irfft(np.fft.rfft(x) / np.sqrt(1 + (f / hz) ** 6), len(x))


def highpass(x: np.ndarray, hz: float) -> np.ndarray:
    return x - lowpass(x, hz)


def blip(f0: float, f1: float) -> np.ndarray:
    """A soft, short "tup": 60 ms, gone before the first syllable is over."""
    x = t(0.06)
    body = sweep(f0, f1, 0.06, 90) * np.exp(-x * 75)
    tick = highpass(rng.standard_normal(len(x)), 3000) * np.exp(-x * 900) * 0.12
    return lowpass(body + tick, 5000) * np.minimum(1, x / 0.0015)


def hit() -> np.ndarray:
    """A sub drop for a picture or the twist."""
    x = t(0.9)
    return lowpass(sweep(150, 38, 0.9, 9) * np.exp(-x * 4.2) + rng.standard_normal(len(x)) * np.exp(-x * 60) * 0.25, 1800)


def switch() -> np.ndarray:
    """A quick breath of air between two chats."""
    x = t(0.32)
    n = highpass(lowpass(rng.standard_normal(len(x)), 5200), 500)
    return n * np.sin(np.pi * np.clip(x / 0.32, 0, 1)) ** 2


def note(n: int) -> float:
    return 440 * 2 ** ((n - 69) / 12)


# Every bed: 8 bars of roots, a 16-step riff over D (None = rest), and how it is played. One per Short, picked by its name.
BEDS = {
    "bed1": {"bpm": 142.0, "roots": [38, 38, 34, 36, 38, 38, 41, 36], "fall": 9, "gain": 0.17,          # sneaky
             "riff": [62, None, 65, 62, None, 69, 68, None, 62, None, 65, 62, None, 60, 61, None]},
    "bed2": {"bpm": 128.0, "roots": [38, 38, 38, 38, 34, 34, 33, 33], "fall": 14, "gain": 0.2,          # tiptoe, a plan forming
             "riff": [62, None, None, 62, None, None, 68, 67, 62, None, None, 62, 65, None, 61, None]},
    "bed3": {"bpm": 150.0, "roots": [38, 36, 34, 33, 38, 36, 34, 33], "fall": 6, "gain": 0.16,          # descending, trouble
             "riff": [74, None, 69, None, 65, None, 69, None, 74, 72, None, 69, None, 65, None, None]},
    "bed4": {"bpm": 136.0, "roots": [38, 38, 41, 41, 43, 43, 36, 36], "fall": 8, "gain": 0.17,          # swagger
             "riff": [62, None, 62, 65, None, 67, None, 62, None, 62, 65, None, 69, None, 67, 65]},
}


def bed(bars: int = 8, bpm: float = 142.0, roots: list = (), riff: list = (), fall: float = 9, gain: float = 0.17) -> np.ndarray:
    """A tense, playful half-time loop in D minor, with room in the middle for voices."""
    beat = 60 / bpm
    total = int(round(bars * 4 * beat * SR))
    out = np.zeros(total + SR * 2)

    def put(at: float, x: np.ndarray, g: float) -> None:
        i = int(at * SR)
        n = min(len(x), len(out) - i)
        out[i:i + n] += x[:n] * g
    kx, sx, hx = t(0.28), t(0.2), t(0.05)
    kick = sweep(150, 46, 0.28, 32) * np.exp(-kx * 11)
    snare = highpass(rng.standard_normal(len(sx)), 900) * np.exp(-sx * 24) + np.sin(2 * np.pi * 190 * sx) * np.exp(-sx * 30)
    hat = highpass(rng.standard_normal(len(hx)), 7000) * np.exp(-hx * 95)
    for b in range(bars):
        b0 = b * 4 * beat
        for k in ((0, 1.5, 2.75) if b % 2 else (0, 2.5)):
            put(b0 + k * beat, kick, 1.0)
        put(b0 + 2 * beat, snare, 0.42)
        for h in range(8):
            put(b0 + h * beat / 2, hat, 0.16 if h % 2 else 0.24)
        if b % 4 == 3:
            for h in range(6):
                put(b0 + (3 + h / 6) * beat, hat, 0.15)
        bx = t(1.7 * beat)
        bass = np.tanh(1.8 * np.sin(2 * np.pi * note(roots[b % 8]) * bx)) * np.exp(-bx * 1.5) * np.minimum(1, bx / 0.004)
        put(b0, bass, 0.62)
        short = int(1.2 * beat * SR)
        put(b0 + 2.5 * beat, bass[:short] * np.linspace(1, 0, short), 0.5)
        for s, n in enumerate(riff):
            if n is not None and not (b % 4 == 3 and s > 11):
                px = t(0.34)
                hz = note(n + (roots[b % 8] - 38 if roots[b % 8] in (33, 34, 36) else 0))
                pluck = sum(np.sin(2 * np.pi * hz * k * px) / k ** 1.4 * np.exp(-px * (fall + 4 * k)) for k in (1, 2, 3, 5))
                put(b0 + s * beat / 4, pluck * np.minimum(1, px / 0.002), gain)
    out[:len(out) - total] += out[total:]                          # tails wrap round: the loop has no seam
    return np.tanh(out[:total] * 0.9)


def noise(s: float) -> np.ndarray:
    return rng.standard_normal(int(s * SR))


def env(s: float, attack: float, fall: float) -> np.ndarray:
    x = t(s)
    return np.minimum(1, x / attack) * np.exp(-np.maximum(0, x - attack) * fall)


def whoosh(s: float, f0: float, f1: float) -> np.ndarray:
    """Air: noise through a filter that sweeps smoothly f0 -> f1 Hz (2026-12-05: band slices sounded like lasers)."""
    x, n = t(s), noise(s)
    fc = f0 * (f1 / f0) ** (x / s)                                     # exponential sweep, one cutoff per sample
    a = 1 - np.exp(-2 * np.pi * fc / SR)
    lo2 = np.zeros_like(n)
    y = y2 = 0.0
    for i in range(len(n)):                                            # two one-pole stages: a soft 12 dB slope
        y += a[i] * (n[i] - y)
        y2 += a[i] * (y - y2)
        lo2[i] = y2
    body = highpass(lo2, 150)
    return body * np.sin(np.pi * np.clip(x / s, 0, 1)) ** 2


def boom(s: float = 0.9, f0: float = 120, f1: float = 34) -> np.ndarray:
    x = t(s)
    body = sweep(f0, f1, s, 7) * np.exp(-x * 3.4)
    thump = lowpass(noise(s), 400) * np.exp(-x * 30) * 0.8
    # a short mid snap, so phone speakers (which drop everything under ~150 Hz) still hear the hit
    snap = highpass(lowpass(noise(s), 3500), 700) * np.exp(-x * 55) * 0.35
    return np.tanh(2.2 * (body + thump) + snap) * np.minimum(1, x / 0.003)


def riser(s: float = 0.55) -> np.ndarray:
    """Pure air rising (a tone in it sounded like a laser)."""
    return whoosh(s, 300, 9000) * (t(s) / s) ** 1.5


def intros() -> list[np.ndarray]:
    """The opening hit, one picked per Short (2026-12-05, user: their Shorts open on a different sound each time).
    Families heard in 10 hit Shorts: quick whoosh, soft swish-pop, deep boom, bass drop, sharp sting, dark riser into a hit."""
    pad = lambda x, s: np.concatenate([x, np.zeros(max(0, int(s * SR) - len(x)))])  # noqa: E731
    def seq(*parts):                                    # (start seconds, sound, gain) laid on one track
        end = max(s + len(x) / SR for s, x, _ in parts)
        out = np.zeros(int(end * SR) + 1)
        for s, x, g in parts:
            i = int(s * SR)
            out[i:i + len(x)] += x * g
        return out
    w_up, w_dn = whoosh(0.35, 400, 6000), whoosh(0.35, 6000, 400)
    return [
        w_up,                                                                       # 1 quick whoosh up
        seq((0, whoosh(0.22, 5000, 900), 0.9), (0.18, blip(900, 500), 0.9)),          # 2 swish into a soft pop
        boom(1.0, 110, 32),                                                         # 3 deep cinematic boom
        seq((0.05, boom(0.9, 70, 28), 1.0)),                                         # 4 bass drop
        seq((0, w_up, 0.8), (0.3, boom(0.6, 130, 45), 0.8)),                         # 5 whoosh into a punch
        seq((0, riser(0.5), 0.7), (0.5, boom(0.7, 95, 35), 0.9)),                    # 6 dark riser into a hit
        pad(lowpass(sweep(55, 48, 1.1, 0.5), 600) * env(1.1, 0.35, 2.2), 1.1),      # 7 low suspense swell
        seq((0, w_dn, 1.0), (0.25, boom(0.5, 160, 60), 0.6)),                        # 8 whoosh down with a thud
    ]


def punch() -> np.ndarray:
    """The boom under an insult or a punchline ([boom] in a script)."""
    x = t(1.0)
    return np.tanh(2.6 * (sweep(140, 30, 1.0, 6) * np.exp(-x * 3) + lowpass(noise(1.0), 250) * np.exp(-x * 25)))


if __name__ == "__main__":
    sfx = ROOT / "public" / "sfx"
    for i, x in enumerate(intros(), 1):
        save(sfx / f"intro{i}.wav", x, 0.85)
    save(sfx / "boom.wav", punch(), 0.9)
    save(sfx / "send.wav", blip(1150, 620), 0.5)
    save(sfx / "receive.wav", blip(760, 430), 0.5)
    save(sfx / "hit.wav", hit(), 0.8)
    save(sfx / "switch.wav", switch(), 0.5)
    for name, how in BEDS.items():
        x = bed(**how)
        save(ROOT / "public" / "music" / f"{name}.flac", np.tile(x, -(-130 * SR // len(x))), 0.8)      # longer than any Short
    print("sounds made")
