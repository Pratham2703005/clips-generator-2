"""The voice engine since 2026-12-23: every character speaks all of their lines in one Gemini 3.8 take, in their own
designed voice (voices.json), one style per line; the lines are then cut apart and laid into the conversation.

Why not one call per chat (the old "duet" engine): two-speaker calls only take Gemini's stock voices, swap speakers now
and then, and leave the pauses to chance. Here a line can't come out in the wrong voice and every gap is ours.
A story costs one call per character (3-4), not per line: the free tier counts requests.
"""
from __future__ import annotations

import base64
import difflib
import hashlib
import json
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

RATE = 24000


class NoVoice(Exception):
    """Gemini gave no audio: quota, outage or a refused text."""


URL = "https://generativelanguage.googleapis.com/v1beta/interactions"


def decode(path: Path, rate: int = RATE) -> np.ndarray:
    return np.frombuffer(subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-ac", "1", "-ar", str(rate), "-f", "f32le", "-"],
                                        capture_output=True, check=True).stdout, np.float32)


def filtered(x: np.ndarray, af: str) -> np.ndarray:
    return np.frombuffer(subprocess.run(["ffmpeg", "-v", "error", "-f", "f32le", "-ar", str(RATE), "-ac", "1", "-i", "-", "-af", af,
                                         "-ar", str(RATE), "-f", "f32le", "-"], input=x.astype(np.float32).tobytes(),
                                        capture_output=True, check=True).stdout, np.float32)


def style(ln, cfg: dict) -> str:
    """The script's delivery plus the channel's pace. A line meant to be slow keeps its own pace."""
    d = ln.delivery or "natural, lively"
    return d if re.search(r"\bslow", d) else f"{d}, {cfg['pace']}"


def body_for(model: str, voice: str, lines: list, cfg: dict) -> dict:
    return {"model": model, "input": [{"type": "user_input", "content": [
        {"type": "text", "text": ln.spoken, "annotations": [{"type": "speech_metadata", "style": style(ln, cfg)}]}
        for ln in lines]}], "response_format": {"type": "audio"}, "generation_config": {"speech_config": [{"voice": voice}]}}


def ask(voice: str, lines: list, cfg: dict, key: str) -> tuple[bytes, str]:
    """The take, from the first model in `models` that still has quota."""
    err = ""
    for model in cfg["models"]:
        for attempt in range(3):
            req = urllib.request.Request(URL, data=json.dumps(body_for(model, voice, lines, cfg)).encode(),
                                         headers={"Content-Type": "application/json", "x-goog-api-key": key})
            try:
                d = json.loads(urllib.request.urlopen(req, timeout=cfg["timeout_seconds"]).read())
                data = [c["data"] for s in d.get("steps", []) for c in s.get("content") or [] if c.get("data")]
                if data:
                    return base64.b64decode(data[-1]), model
                err += f"{model}: no audio ({str(d)[:160]}); "
            except urllib.error.HTTPError as e:
                msg = e.read()[:600].decode("utf-8", "replace")
                err += f"{model}: HTTP {e.code} {msg[:160]}; "
                if e.code == 429 and re.search(r"per.?day", msg, re.I):
                    break                                   # today's quota is gone: the next model has its own
                if e.code == 400:
                    break
            except (TimeoutError, OSError) as e:
                err += f"{model}: {e}; "
            time.sleep(20 * (attempt + 1))                  # 3 requests a minute on the free tier
    raise NoVoice(err)


def norm(w: str) -> str:
    return re.sub(r"[^a-z0-9]", "", w.lower())


ONES = ("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen "
        "eighteen nineteen").split()
TENS = "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()


def spell(n: int) -> list[str]:
    if n < 20:
        return [ONES[n]]
    if n < 100:
        return [TENS[n // 10]] + ([ONES[n % 10]] if n % 10 else [])
    for size, name in ((10 ** 9, "billion"), (10 ** 6, "million"), (1000, "thousand"), (100, "hundred")):
        if n >= size:
            return spell(n // size) + [name] + (spell(n % size) if n % size else [])
    return []


def tokens(text: str) -> list[str]:
    """Words as Whisper and the script can both be read: "$20,000" and "twenty thousand" are the same (2026-12-23: the line
    "TWENTY THOUSAND!" counted as not heard)."""
    out = []
    for w in re.split(r"[\s-]+", re.sub(r"(?<=\d),(?=\d)", "", text)):
        w = norm(w)
        out += spell(int(w)) if w.isdigit() and len(w) < 11 else [w] if w else []
    return out


def words_of(x16: np.ndarray, model) -> list[tuple[str, float, float]]:
    segs, _ = model.transcribe(x16, language="en", word_timestamps=True, beam_size=1, temperature=0.0, condition_on_previous_text=False)
    whole: list[list] = []                                  # Whisper hands out "$20" and ",000" as two words
    for w in (w for s in segs for w in s.words):
        if whole and re.match(r"^,\d{3}", w.word.strip()) and whole[-1][0][-1:].isdigit():
            whole[-1][0] += w.word.strip()
            whole[-1][2] = w.end
        else:
            whole.append([w.word.strip(), w.start, w.end])
    out = []
    for text, a, b in whole:
        ts = tokens(text)
        step = (b - a) / max(1, len(ts))
        out += [(t, a + k * step, a + (k + 1) * step) for k, t in enumerate(ts)]
    return out


def widest_quiet(env: np.ndarray, a: int, b: int) -> int:
    """The middle of the longest quiet run in env[a:b] (not its quietest sample: that can sit inside a closing "b" or "m",
    2026-12-23, "submarine" lost its end)."""
    part = env[a:b]
    quiet = part < max(part.min() * 3, np.median(env) * 0.12, np.percentile(env, 95) * 0.04)   # digital silence has no minimum to go by
    best, start = (0, int(part.argmin())), None
    for i, q in enumerate(np.append(quiet, False)):
        if q and start is None:
            start = i
        elif not q and start is not None:
            best = max(best, (i - start, (i + start) // 2))
            start = None
    return a + best[1]


def split(x16: np.ndarray, lines: list, model) -> tuple[list[tuple[float, float]], list[float]]:
    """(start, end) of each line in a take, and the share of its words that were heard. A cut sits in the quietest spot
    between the last word of one line and the first word of the next."""
    heard = words_of(x16, model)
    said = [(w, i) for i, ln in enumerate(lines) for w in tokens(ln.text)]
    got: dict[int, list] = {}
    sm = difflib.SequenceMatcher(None, [w for w, _ in said], [h[0] for h in heard], autojunk=False)
    for a, b, n in sm.get_matching_blocks():
        for k in range(n):
            got.setdefault(said[a + k][1], []).append(heard[b + k][1:])
    total = len(x16) / 16000
    count = [max(1, sum(i == j for _, j in said)) for i in range(len(lines))]
    share = [len(got.get(i, [])) / count[i] for i in range(len(lines))]
    first = {i: t[0][0] for i, t in got.items()}
    last = {i: t[-1][1] for i, t in got.items()}
    env = np.sqrt(np.convolve(x16 ** 2, np.ones(480) / 480, "same") + 1e-12)
    cuts = [0.0]
    for i in range(len(lines) - 1):
        lo = last.get(i, max([last[j] for j in range(i) if j in last] or [0.0]))
        hi = first.get(i + 1, min([first[j] for j in range(i + 1, len(lines)) if j in first] or [total]))
        if i not in last or i + 1 not in first:             # one side was not heard: share the stretch by word count
            a, b = (count[i], count[i + 1])
            mid = lo + (hi - lo) * (a / (a + b) if i not in last and i + 1 not in first else 0.9 if i not in last else 0.1)
            lo, hi = mid - 0.4, mid + 0.4
        lo, hi = min(lo, hi) - 0.1, max(lo, hi) + 0.15      # Whisper ends words early and starts them late
        a, b = max(0, int(max(lo, cuts[-1] + 0.1) * 16000)), min(len(env), int(hi * 16000))
        cuts.append(widest_quiet(env, a, b) / 16000 if b > a + 160 else max(cuts[-1] + 0.05, (lo + hi) / 2))
    cuts.append(total)
    return list(zip(cuts, cuts[1:])), share


def tidy(x: np.ndarray, pause: float) -> np.ndarray:
    """Silence off both ends, inner pauses cut to `pause` s, a 4 ms fade so no cut clicks."""
    env = np.sqrt(np.convolve(x ** 2, np.ones(360) / 360, "same") + 1e-12)
    loud = env > max(env.max() * 0.018, 0.0016)
    if not loud.any():
        return x
    idx = np.flatnonzero(loud)
    pad = int(0.035 * RATE)
    keep = np.zeros(len(x), bool)
    keep[max(0, idx[0] - pad):idx[-1] + int(0.11 * RATE)] = True
    if pause:
        quiet, start, most = ~loud, None, int(pause * RATE)
        for i in range(idx[0], idx[-1] + 1):
            if quiet[i] and start is None:
                start = i
            elif not quiet[i] and start is not None:
                if i - start > most:
                    keep[start + most // 2:i - most // 2] = False
                start = None
    y = x[keep].copy()
    f = min(96, len(y) // 4)
    if f:
        y[:f] *= np.linspace(0, 1, f)
        y[-f:] *= np.linspace(1, 0, f)
    return y


def level(x: np.ndarray, shout: bool, cfg: dict) -> np.ndarray:
    """Whispers stay audible on a phone and shouts stay shouts: every line moves most of the way to one loudness."""
    env = np.sqrt(np.convolve(x ** 2, np.ones(1200) / 1200, "same") + 1e-12)
    rms = float(np.sqrt((x[env > env.max() * 0.15] ** 2).mean()))
    goal = 0.105 * (1.22 if shout else 1.0)
    return x * (goal / max(rms, 1e-4)) ** cfg.get("level_amount", 0.85)


def line_file(work: Path, voice: str, ln, cfg: dict) -> Path:
    return work / "lines" / (hashlib.sha1(json.dumps([voice, ln.spoken, style(ln, cfg)]).encode()).hexdigest()[:16] + ".wav")


def recorded(story, work: Path, voice: str, ln, cfg: dict) -> Path | None:
    """The line's recording: from this run, or kept with the story (stories/<name>/voice/<hash>.flac)."""
    f = line_file(work, voice, ln, cfg)
    kept = story.folder / "voice" / f"{f.stem}.flac"
    return f if f.is_file() else kept if kept.is_file() else None


def keep(story, book: dict, cfg: dict, work: Path) -> int:
    """This run's recordings go into the story's folder (lossless, ~2 MB a story)."""
    new = {line_file(work, book[ln.who]["voice"], ln, cfg) for c in story.chats for ln in c.lines}
    new = [f for f in sorted(new) if f.is_file()]
    (story.folder / "voice").mkdir(exist_ok=True)
    for f in new:
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(f), str(story.folder / "voice" / f"{f.stem}.flac")], check=True)
    return len(new)


def write_wav(path: Path, x: np.ndarray) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(RATE)
        w.writeframes((np.clip(x, -1, 1) * 32767).astype("<i2").tobytes())


def speed_for(rate: float, cfg: dict) -> float:
    """How much a character's lines are stretched to come to the channel's talking speed."""
    return round(min(cfg["solo_max_speed"], max(cfg["solo_min_speed"], cfg["talk_wps"] / rate)), 3)


def pace(clips: list[np.ndarray], lines: list) -> float:
    return sum(len(tokens(ln.text)) for ln in lines) / max(0.1, sum(map(len, clips)) / RATE)


def takes(story, book: dict, cfg: dict, work: Path, key, whisper, redo: frozenset = frozenset()) -> dict[str, list]:
    """Every line as its own file: only new or changed lines are asked for, all of a character's in one request, so a good
    take survives an edit elsewhere. Lines are the same when text, delivery and voice are. `redo`: ids of lines to record
    again whatever is there. One character's failure keeps the others' takes for the next try (2026-12-23: they were lost)."""
    by: dict[str, list] = {}
    for c in story.chats:
        for ln in c.lines:
            by.setdefault(ln.who, []).append(ln)
    todo = []
    for who, lines in by.items():
        voice = book[who]["voice"]
        new = [ln for ln in lines if id(ln) in redo or (not redo and (who in cfg.get("again", ()) or not recorded(story, work, voice, ln, cfg)))]
        print(f"{who}: {len(lines) - len(new)} lines kept, {len(new)} to voice", flush=True)
        if new:
            todo.append((who, voice, new))

    def record(job, n: int):
        who, voice, new = job
        try:
            wav, model = ask(voice, new, cfg, key())
        except NoVoice as e:
            return None, f"{who}: {e}"
        raw = work / f"solo-{who}-{n}.raw.wav"
        raw.write_bytes(wav)
        return raw, model
    failed = []
    for n in range(1, cfg["slow_retakes"] + 2):             # a drawling take is asked for once more, the faster one stays
        if not todo:
            break
        with ThreadPoolExecutor(3) as ex:
            got = list(ex.map(lambda j: record(j, n), todo))
        again = []
        for job, (raw, model) in zip(todo, got):
            who, voice, new = job
            have = [recorded(story, work, voice, ln, cfg) for ln in new]
            if raw is None:
                print(model, flush=True)
                failed += [model] if not all(have) else []
                continue
            x = decode(raw)
            spans, _ = split(decode(raw, 16000), new, whisper())
            cut = [x[int(a * RATE):int(b * RATE)] for a, b in spans]
            wps = pace([tidy(c, cfg["solo_pause_trim"]) for c in cut], new)
            old = pace([tidy(decode(f), cfg["solo_pause_trim"]) for f in have], new) if all(have) and not redo else 0
            print(f"{who}: {len(new)} lines from {model}, {wps:.1f} words a second", flush=True)
            if wps > old:
                for ln, c in zip(new, cut):
                    write_wav(line_file(work, voice, ln, cfg), c)
            if wps < cfg["slow_wps"] and sum(len(tokens(ln.text)) for ln in new) > 25 and not redo:
                again.append(job)
        todo = again
    if failed:
        raise NoVoice("; ".join(failed))
    return by


def sounds_same(want: str, near: str) -> bool:
    """Only spelled differently ("grey" heard as "gray"): not worth a Gemini request (2026-12-24)."""
    return difflib.SequenceMatcher(None, want.replace(" ", ""), near.replace(" ", ""), autojunk=False).ratio() >= 0.75


def recheck(x: np.ndarray, tl: list[dict], model) -> tuple[list[str], list[int]]:
    """Listens to the finished track once more: a line whose words are gone was cut wrong or badly spoken."""
    x16 = filtered16(x)
    heard = words_of(x16, model)
    said = [(w, i) for i, ln in enumerate(tl) for w in tokens(ln["text"])]
    ok = [0] * len(tl)
    for a, _, n in difflib.SequenceMatcher(None, [w for w, _ in said], [h[0] for h in heard], autojunk=False).get_matching_blocks():
        for k in range(n):
            ok[said[a + k][1]] += 1
    out, which = [], []
    for i, ln in enumerate(tl):
        want = sum(i == j for _, j in said)
        if want and ok[i] / want < 0.6:
            near = " ".join(h[0] for h in heard if ln["start"] - 0.2 <= h[1] <= ln["end"])
            if sounds_same(" ".join(tokens(ln["text"])), near):
                continue
            out.append(f'  {ln["start"]:.1f} s {ln["who"]}: "{ln["text"][:60]}" sounds like "{near}"')
            which.append(i)
    return out, which


def filtered16(x: np.ndarray) -> np.ndarray:
    return np.frombuffer(subprocess.run(["ffmpeg", "-v", "error", "-f", "f32le", "-ar", str(RATE), "-ac", "1", "-i", "-", "-ar", "16000",
                                         "-f", "f32le", "-"], input=x.astype(np.float32).tobytes(), capture_output=True, check=True).stdout, np.float32)


def lay(story, raw: dict, book: dict, cfg: dict, work: Path) -> tuple[np.ndarray, list[dict], float]:
    """Every recorded line brought to one talking speed and loudness, and laid into the conversation."""
    clips = {}
    for who, lines in raw.items():
        voice = book[who]["voice"]
        for ln in lines:
            clips[id(ln)] = tidy(decode(recorded(story, work, voice, ln, cfg)), cfg["solo_pause_trim"])
    # every character is brought to the same talking speed: takes differ a lot (2026-12-23: 2.6 to 4.1 words a second), and one
    # drawling voice makes the whole Short drag. Up to solo_max_speed: past that a smooth voice turns papery.
    jobs = {}
    for who, lines in raw.items():
        rate = pace([clips[id(ln)] for ln in lines], lines)
        speed = speed_for(rate, cfg)
        print(f"{who}: {rate:.1f} words a second, tempo {speed}x", flush=True)
        jobs.update({id(ln): speed for ln in lines if speed != 1.0})
    with ThreadPoolExecutor(6) as ex:
        ys = list(ex.map(lambda k: filtered(np.concatenate([clips[k], np.zeros(2400, np.float32)]),
                                            f"rubberband=tempo={jobs[k]}:window=standard:pitchq=quality"), jobs))
    clips.update({k: tidy(y, 0) for k, y in zip(jobs, ys)})
    track, t, tl = [], 0.0, []

    def quiet(s: float) -> None:
        nonlocal t
        n = int(s * RATE)
        track.append(np.zeros(n, np.float32))
        t += n / RATE
    quiet(cfg["lead_in"])
    for n, chat in enumerate(story.chats):
        for i, ln in enumerate(chat.lines):
            prev = chat.lines[i - 1] if i else None
            if i:
                quiet(cfg["boom_beat"] if prev.boom else cfg["line_gap"])
            elif n:
                quiet(cfg["chat_gap"])
            if ln.beat:
                quiet(cfg["beat"])
            y = level(clips[id(ln)], ln.text.upper() == ln.text or "shout" in ln.delivery or "scream" in ln.delivery, cfg)
            start = t
            track.append(y)
            t += len(y) / RATE
            tl.append({"said_end": round(t - 0.06, 3), "chat": n, "side": ln.side, "who": ln.who, "text": ln.text, "image": ln.image,
                       "image_after": ln.image_after, "boom": ln.boom, "beat": cfg["beat"] if ln.beat else 0, "start": round(start, 3), "end": round(t, 3)})
    return np.concatenate(track), tl, t


def build(story, book: dict, cfg: dict, work: Path, key, whisper) -> tuple[np.ndarray, list[dict], float]:
    """(the voice track, the timeline's lines, seconds). Nobody listens before it is posted, so a line that can't be
    understood is recorded again by itself; if Gemini can't, the first recording stays."""
    try:
        raw = takes(story, book, cfg, work, key, whisper)
    except NoVoice as e:
        sys.exit(f"no voice: {e}")
    every = [ln for c in story.chats for ln in c.lines]
    x, tl, t = lay(story, raw, book, cfg, work)
    low, which = recheck(x, tl, whisper())
    for _ in range(cfg["fix_rounds"]):
        if not which:
            break
        print("not understood, recording again:" + "".join("\n" + s for s in low), flush=True)
        before = {}
        for i in which:
            f = line_file(work, book[every[i].who]["voice"], every[i], cfg)
            before[f] = f.read_bytes() if f.is_file() else None
        takes(story, book, cfg, work, key, whisper, frozenset(id(every[i]) for i in which))
        x2, tl2, t2 = lay(story, raw, book, cfg, work)
        low2, which2 = recheck(x2, tl2, whisper())
        if len(which2) >= len(which):                       # no better: Whisper dislikes the word, not the voice
            for f, b in before.items():
                f.unlink(missing_ok=True) if b is None else f.write_bytes(b)
            break
        x, tl, t, low, which = x2, tl2, t2, low2, which2
    (work / "voice-check.txt").write_text("\n".join(low), encoding="utf-8")
    print(f"voice check: {len(low)} line(s) to listen to" + "".join("\n" + s for s in low), flush=True)
    return x, tl, t
