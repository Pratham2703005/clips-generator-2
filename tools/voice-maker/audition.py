"""Tries Gemini voices for a part: two voices per call (the most one call takes), the same lines each, then measures
every line's pitch so a voice that drifts out of its range shows up as numbers, not just a feeling.

  python tools/voice-maker/audition.py girl Aoede Achernar Callirrhoe Erinome
  python tools/voice-maker/audition.py guy Puck Orus

Takes land in work/audition/<part>-<voice>.wav (kept: a voice already tried is not asked for again).
"""
from __future__ import annotations

import subprocess
import sys
import wave
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import make_voice as mv  # noqa: E402

PARTS = {
    # 2026-12-07 (user): "more young and hot girl voice, male voice thodi teen-adult wali"
    "hotgirl": ("American woman, 19, a hot, confident college girl: young, smooth, a little husky and breathy, teasing and "
                "sassy, a grown woman's voice, never childish or squeaky.",
                ["TYLER. Where is the food from the blue box?!", "A raccoon. Opened the fridge. Ate with a FORK.",
                 "Tyler... that wasn't meatloaf.", "Neither can you, apparently."]),
    "teenguy": ("American guy, 18-19, a college freshman: a light, young, clearly male voice that has fully broken, "
                "goofy, talks fast and cracks a little when he panics, never a child's voice, never a woman's.",
                ["Never seen it in my life, babe.", "He was a very polite raccoon.", "DOG FOOD?! Babe, I said I'd MARRY you for that!",
                 "HE CAN'T EVEN READ!"]),
    "girl": ("American woman, 23, flirty and confident: a warm, slightly breathy, playful voice with a smile in it, teasing, "
             "never shrill, never childish.",
             ["Hey you. You left your hoodie at my place.", "Bring snacks, big guy.", "Depends on the sofa.",
              "Wow. You really thought I'd fall for that?"]),
    "guy": ("American man, 25, a regular guy with a clear young male voice in a normal low register: a bad liar who talks fast "
            "when he panics, but his voice stays a man's voice.",
            ["Oh yeah. Of course. The gym.", "WAIT. Leg day?", "Bro. I need to learn to lift by six AM.",
             "Your brother is a liar."]),
    "mom": ("American mother, 50, a nosy, savage bully-mom: sharp, shrill, fast, machine-gun insults, loving every roast.",
            ["You're my son's new girlfriend, huh?", "I saw your profile picture, sweetheart.", "Is that a forehead or a landing strip?",
             "Oh, don't cry, honey. You'll flood the kitchen."]),
    "mom2": ("American mother, 50, a savage bully-mom: LOUD, SHRILL, SCREECHY, nasal, machine-gun fast, cackling at her own roasts, "
             "every insult hit hard like a stand-up punchline, zero softness.",
             ["You're my son's new girlfriend, HUH?", "I saw your profile picture, sweetheart!", "Is that a FOREHEAD or a LANDING STRIP?!",
              "Oh, don't cry, honey! You'll FLOOD the kitchen!"]),
    "gf": ("American woman, 21, a sweet young girlfriend: bright, breathy and a bit whiny, earnest, easily offended.",
           ["Hi Mrs. Susan! I'm so happy to meet you!", "Wait. What did you just call me?", "I DON'T have a big forehead!",
            "Peter! Your mom is being so mean to me!"]),
}


def pitch(x: np.ndarray) -> float | None:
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


def main() -> None:
    part, voices = sys.argv[1], sys.argv[2:]
    note, lines = PARTS[part]
    out = mv.ROOT / "work" / "audition"
    out.mkdir(parents=True, exist_ok=True)
    cfg = mv.tomllib.loads((HERE / "config.toml").read_text(encoding="utf-8"))
    for a, b in zip(voices[::2], voices[1::2]):
        if (out / f"{part}-{a}.wav").is_file() and (out / f"{part}-{b}.wav").is_file():
            continue
        people = {"one": {"name": "One", "voice": a, "notes": f"One: {note}"},
                  "two": {"name": "Two", "voice": b, "notes": f"Two: {note}"}}
        chat = mv.st.Chat("audition", "one", "two",
                          [mv.st.Line("me", "one", t) for t in lines] + [mv.st.Line("them", "two", t) for t in lines])
        pcm = mv.call_tts(mv.prompt_for(chat, people, {**cfg, "direction": "Read these lines one after another, fully in character, as loud, fast and over the top as the character note says." if part == "mom2" else "Read these lines one after another, in character."}),
                          chat, people, cfg, mv.api_key(cfg))
        both = out / f"{part}-{a}+{b}.wav"
        with wave.open(str(both), "wb") as w:
            w.setnchannels(1), w.setsampwidth(2), w.setframerate(mv.RATE)
            w.writeframes(pcm)
        x = np.frombuffer(pcm, "<i2").astype(np.float32) / 32768
        half = len(x) // 2                                   # the first voice reads first: split near the middle silence
        quiet = np.convolve(np.abs(x), np.ones(2400) / 2400, "same")
        cut = half - 12000 + int(quiet[half - 12000:half + 12000].argmin())
        for v, seg in ((a, x[:cut]), (b, x[cut:])):
            with wave.open(str(out / f"{part}-{v}.wav"), "wb") as w:
                w.setnchannels(1), w.setsampwidth(2), w.setframerate(mv.RATE)
                w.writeframes((seg * 32767).astype("<i2").tobytes())
    for v in voices:
        f = out / f"{part}-{v}.wav"
        x = np.frombuffer(subprocess.run(["ffmpeg", "-v", "error", "-i", str(f), "-f", "f32le", "-ac", "1", "-ar", "16000", "-"],
                                         capture_output=True).stdout, np.float32)
        chunks = [x[i:i + 16000] for i in range(0, len(x), 16000)]
        hz = [p for p in (pitch(c) for c in chunks) if p]
        print(f"{v:14} median {np.median(hz):5.0f} Hz | each second: {[round(h) for h in hz]}")


if __name__ == "__main__":
    main()
