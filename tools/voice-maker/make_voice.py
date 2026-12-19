"""The story's voice track and when each line starts.

  python tools/voice-maker/make_voice.py stories/duck        -> work/duck/voice.wav, timeline.json

Raw takes are kept (work/<story>/chat1.raw.wav) and reused while the chat's lines, cast and direction stay the same, so a
re-render never spends another Gemini call.
"""
from __future__ import annotations

import base64
import difflib
import hashlib
import json
import os
import re
import socket
import subprocess
import sys
import tomllib
import urllib.error
import urllib.request
import wave
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
import story as st  # noqa: E402

RATE = 24000
_gai = socket.getaddrinfo          # IPv6 hangs on this PC (2026-12-02)
socket.getaddrinfo = lambda h, p, f=0, *a, **k: _gai(h, p, socket.AF_INET, *a, **k)


def api_key(cfg: dict) -> str:
    if os.environ.get(cfg["key_env"]):
        return os.environ[cfg["key_env"]]
    for f in cfg["env_files"]:
        p = (HERE / f).resolve()
        if p.is_file():
            for raw in p.read_text(encoding="utf-8").splitlines():
                m = re.match(rf"^\s*{cfg['key_env']}\s*=\s*(.*?)\s*$", raw)
                if m and m.group(1).strip("'\""):
                    return m.group(1).strip("'\"")
    sys.exit(f"no {cfg['key_env']} in the environment or in {', '.join(cfg['env_files'])}")


def speakers(chat: st.Chat) -> list[str]:
    """Who talks first comes first: Gemini seemed to hand out the voices by order of appearance (2026-12-05: in the chats
    the other person opened, Tyler got her voice)."""
    return list(dict.fromkeys(ln.who for ln in chat.lines))


def prompt_for(chat: st.Chat, people: dict, cfg: dict) -> str:
    notes = [cfg["direction"]] + [people[c]["notes"] for c in speakers(chat)]
    told = [f'{people[ln.who]["name"]}, "{ln.text}": {ln.delivery}' for ln in chat.lines if ln.delivery]
    if told:
        notes.append("How to say each line:\n" + "\n".join(told))
    return "\n".join(notes) + "\n\n" + "\n".join(f'{people[ln.who]["name"]}: {ln.text}' for ln in chat.lines)


def call_tts(prompt: str, chat: st.Chat, people: dict, cfg: dict, key: str) -> bytes:
    if cfg["model"].startswith("gemini-3"):
        # the 3.x voices take one part per line: who speaks, and how, as an inline [tag] (they refuse director notes)
        contents = [{"role": "user", "parts": [{"text": f"[{people[ln.who]['tag']}, {ln.delivery or 'lively'}] {ln.text}",
                                                "speechMetadata": {"speaker": people[ln.who]["name"]}} for ln in chat.lines]}]
    else:
        contents = [{"parts": [{"text": prompt}]}]
    body = {"contents": contents, "generationConfig": {
        "responseModalities": ["AUDIO"],
        "speechConfig": {"multiSpeakerVoiceConfig": {"speakerVoiceConfigs": [
            {"speaker": people[c]["name"], "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": people[c]["voice"]}}}
            for c in speakers(chat)]}}}}
    req = urllib.request.Request(f"https://generativelanguage.googleapis.com/v1beta/models/{cfg['model']}:generateContent",
                                 data=json.dumps(body).encode(), headers={"Content-Type": "application/json", "x-goog-api-key": key})
    try:
        data = json.loads(urllib.request.urlopen(req, timeout=cfg["timeout_seconds"]).read())
    except urllib.error.HTTPError as e:
        sys.exit(f"Gemini HTTP {e.code}: {e.read()[:300].decode('utf-8', 'replace')}")
    for part in (data.get("candidates") or [{}])[0].get("content", {}).get("parts", []):
        if "inlineData" in part:
            return base64.b64decode(part["inlineData"]["data"])
    sys.exit(f"Gemini sent no audio: {json.dumps(data)[:300]}")


def seconds(path: Path) -> float:
    with wave.open(str(path)) as w:
        return w.getnframes() / w.getframerate()


def norm(word: str) -> str:
    return re.sub(r"[^a-z0-9]", "", word.lower())


def line_starts(wav: Path, chat: st.Chat, model) -> list[tuple[float, float]]:
    """(start, end) of every line: Whisper's word times matched to the script's words; a line Whisper missed sits
    between its neighbours by word count."""
    # decoded with ffmpeg: faster-whisper's own decoder breaks on some PyAV versions (2026-12-02)
    pcm = subprocess.run(["ffmpeg", "-v", "error", "-i", str(wav), "-f", "f32le", "-ac", "1", "-ar", "16000", "-"],
                         capture_output=True, check=True).stdout
    segs, _ = model.transcribe(np.frombuffer(pcm, np.float32), language="en", word_timestamps=True,
                               beam_size=1, temperature=0.0, condition_on_previous_text=False)
    heard = [(norm(w.word), w.start, w.end) for s in segs for w in s.words if norm(w.word)]
    said = [(norm(w), i) for i, ln in enumerate(chat.lines) for w in ln.text.split() if norm(w)]
    times: dict[int, list[tuple[float, float]]] = {}
    sm = difflib.SequenceMatcher(None, [w for w, _ in said], [h[0] for h in heard], autojunk=False)
    hit = 0
    for a, b, n in sm.get_matching_blocks():
        for k in range(n):
            times.setdefault(said[a + k][1], []).append(heard[b + k][1:])
            hit += 1
    print(f"  matched {hit}/{len(said)} words, {len(times)}/{len(chat.lines)} lines", flush=True)
    total = seconds(wav)
    starts = {i: t[0][0] for i, t in times.items()}
    starts.setdefault(0, 0.0)
    known = sorted(starts) + [len(chat.lines)]
    out = []
    for lo, hi in zip(known, known[1:]):
        t0, t1 = starts[lo], starts.get(hi, total)
        counts = [max(1, len(chat.lines[i].text.split())) for i in range(lo, hi)]
        t = t0
        for c in counts:
            out.append(t)
            t += (t1 - t0) * c / sum(counts)
    spans = list(zip(out, out[1:] + [total]))
    # the last spoken word of each line, where Whisper heard one (a punchline's boom goes right after it)
    said_end = [times[i][-1][1] if i in times else b for i, (_, b) in enumerate(spans)]
    line_starts.said_end = said_end
    return spans


def line_pitch(x: np.ndarray) -> float | None:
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
        _whisper = WhisperModel("small", device="cpu", compute_type="int8", cpu_threads=6)  # the defaults ran for minutes (2026-12-02)
    return _whisper


def wrong_voice_share(wav: Path, chat: st.Chat, people: dict) -> float:
    """Share of a raw take's lines whose pitch is far from their speaker's and nearer the other person's."""
    x = np.frombuffer(subprocess.run(["ffmpeg", "-v", "error", "-i", str(wav), "-f", "f32le", "-ac", "1", "-ar", "16000", "-"],
                                     capture_output=True, check=True).stdout, np.float32)
    bad = total = 0
    for (a, b), ln in zip(line_starts(wav, chat, whisper()), chat.lines):
        hz = line_pitch(x[int(a * 16000):int(b * 16000)])
        if hz is None:
            continue
        other = chat.them if ln.who == chat.me else chat.me
        own, theirs = people[ln.who]["hz"], people[other]["hz"]
        total += 1
        bad += abs(12 * np.log2(hz / own)) > 7 and abs(12 * np.log2(hz / theirs)) < abs(12 * np.log2(hz / own))
    return bad / total if total else 0.0


def check_voices(work: Path, timeline: list[dict], people: dict, s) -> None:
    """Every line's pitch against its character's own (2026-12-05: Tyler came out in a woman's range and nobody noticed).
    A line far from its speaker and nearer the other person's voice is named: listen to it, or re-take that chat."""
    x = {}
    for n in range(len(s.chats)):
        x[n] = np.frombuffer(subprocess.run(["ffmpeg", "-v", "error", "-i", str(work / f"chat{n + 1}.wav"), "-f", "f32le", "-ac", "1",
                                             "-ar", "16000", "-"], capture_output=True, check=True).stdout, np.float32)
    off, start = [], {}
    for ln in timeline:
        start.setdefault(ln["chat"], ln["start"])
    for ln in timeline:
        chat = s.chats[ln["chat"]]
        other = chat.them if ln["who"] == chat.me else chat.me
        a, b = ln["start"] - start[ln["chat"]], ln["end"] - start[ln["chat"]]
        hz = line_pitch(x[ln["chat"]][int(a * 16000):int(b * 16000)])
        if hz is None:
            continue
        up = settings(s.folder)[0].get("pitch_up", 1.0)
        own = people[ln["who"]]["hz"] * up * 2 ** (people[ln["who"]].get("pitch", 0.0) / 12)
        theirs = people[other]["hz"] * up * 2 ** (people[other].get("pitch", 0.0) / 12)
        st_own, st_other = abs(12 * np.log2(hz / own)), abs(12 * np.log2(hz / theirs))
        if st_own > 7 and st_other < st_own:
            off.append(f'  {people[ln["who"]]["name"]} at {ln["start"]:.1f} s, {hz:.0f} Hz (theirs {own}): "{ln["text"][:50]}"')
    print(f"voice check: {len(off)} line(s) to listen to (pitch far from their own, nearer the other voice)" + ("".join("\n" + o for o in off) if off else ""), flush=True)
    (work / "voice-check.txt").write_text("\n".join(off), encoding="utf-8")


def add_beats(cut: Path, spans: list, saids: list, lines: list, beat: float, last_chat: bool) -> tuple[list, list]:
    """A pause of `beat` s just after every [boom] punchline, so the 1 s boom lands in it and not on the next line
    (2026-12-07: lines follow 0.13 s apart, and the boom muffled "That's not funny, bro"). Not after the story's last
    line: the tail is there."""
    marks = [said + 0.03 for i, (ln, said) in enumerate(zip(lines, saids))
             if ln.boom and beat > 0 and not (last_chat and i == len(lines) - 1)]
    if not marks:
        return spans, saids
    x = np.frombuffer(subprocess.run(["ffmpeg", "-v", "error", "-i", str(cut), "-ac", "1", "-ar", str(RATE), "-f", "f32le", "-"],
                                     capture_output=True, check=True).stdout, np.float32)
    pieces, prev = [], 0
    for m in marks:
        k = min(len(x), int(m * RATE))
        pieces += [x[prev:k], np.zeros(int(beat * RATE), np.float32)]
        prev = k
    pieces.append(x[prev:])
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "f32le", "-ar", str(RATE), "-ac", "1", "-i", "-", "-ar", str(RATE), str(cut)],
                   input=np.concatenate(pieces).tobytes(), check=True)

    def shift(v: float) -> float:
        return v + beat * sum(m < v for m in marks)
    return [(shift(a), shift(b)) for a, b in spans], [shift(v) for v in saids]


def settings(folder: Path) -> tuple[dict, dict]:
    """config.toml, then the story's own voice.toml on top: any config key, and [cast.<id>] to change a character for
    this story only (voice, hz, tag, notes, pitch). 2026-12-07: the same story with the raw voice and with new voices."""
    cfg, people = tomllib.loads((HERE / "config.toml").read_text(encoding="utf-8")), st.cast()
    own = folder / "voice.toml"
    if own.is_file():
        o = tomllib.loads(own.read_text(encoding="utf-8"))
        # unknown keys stop the run: a key written under the wrong [table] is silently ignored otherwise (2026-12-07:
        # `direction` appended after [cast.tyler] became Tyler's)
        bad = [k for k in o if k != "cast" and k not in cfg] + [
            f"cast.{c}.{k}" for c, ch in o.get("cast", {}).items() for k in ch if k not in {"name", "voice", "hz", "tag", "notes", "pitch"}]
        bad += [f"cast.{c}" for c in o.get("cast", {}) if c not in people]
        if bad:
            sys.exit(f"{own}: unknown setting(s) {', '.join(bad)}")
        for cid, change in o.pop("cast", {}).items():
            people[cid] = {**people[cid], **change}
        cfg.update(o)
    return cfg, people


def pitch_lines(cut: Path, spans: list, saids: list, lines: list, people: dict) -> None:
    """Shifts each character's lines by their own `pitch` (semitones; duration kept), cut in the gap between two lines.
    Small steps only: +3.4 semitones on both voices made two adults sound like small children (2026-12-05)."""
    steps = [people[ln.who].get("pitch", 0.0) for ln in lines]
    if not any(steps):
        return
    x = np.frombuffer(subprocess.run(["ffmpeg", "-v", "error", "-i", str(cut), "-ac", "1", "-ar", str(RATE), "-f", "f32le", "-"],
                                     capture_output=True, check=True).stdout, np.float32)
    cuts = [0] + [int(RATE * (saids[i] + spans[i + 1][0]) / 2) for i in range(len(lines) - 1)] + [len(x)]
    out = []
    for i, k in enumerate(steps):
        seg = x[cuts[i]:cuts[i + 1]]
        if k and len(seg) > RATE // 20:
            y = np.frombuffer(subprocess.run(
                ["ffmpeg", "-v", "error", "-f", "f32le", "-ar", str(RATE), "-ac", "1", "-i", "-", "-af",
                 f"rubberband=pitch={2 ** (k / 12):.5f}:pitchq=quality:window=standard", "-f", "f32le", "-"],
                input=seg.tobytes(), capture_output=True, check=True).stdout, np.float32)
            seg = np.pad(y, (0, max(0, len(seg) - len(y))))[:len(seg)]   # same length: the timings stay right
        out.append(seg)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "f32le", "-ar", str(RATE), "-ac", "1", "-i", "-", "-ar", str(RATE), str(cut)],
                   input=np.concatenate(out).tobytes(), check=True)


def main() -> None:
    s = st.load(Path(sys.argv[1]))
    cfg, people = settings(s.folder)
    work = ROOT / "work" / s.folder.name
    work.mkdir(parents=True, exist_ok=True)
    key = None
    for n, chat in enumerate(s.chats, 1):
        raw, stamp = work / f"chat{n}.raw.wav", work / f"chat{n}.hash"
        prompt = prompt_for(chat, people, cfg)
        digest = hashlib.sha1((prompt + cfg["model"] + people[chat.me]["voice"] + people[chat.them]["voice"]).encode()).hexdigest()
        if raw.is_file() and stamp.is_file() and stamp.read_text() == digest:
            print(f"chat {n}: take kept", flush=True)
            continue
        key = key or api_key(cfg)
        for attempt in range(1, cfg.get("voice_retries", 2) + 2):
            print(f"chat {n}: asking Gemini ({len(chat.lines)} lines){' again' if attempt > 1 else ''}", flush=True)
            pcm = call_tts(prompt, chat, people, cfg, key)
            with wave.open(str(raw), "wb") as w:
                w.setnchannels(1), w.setsampwidth(2), w.setframerate(RATE)
                w.writeframes(pcm)
            wrong = wrong_voice_share(raw, chat, people)
            print(f"chat {n}: {seconds(raw):.1f} s, {wrong:.0%} of lines in the other person's range", flush=True)
            if wrong <= cfg.get("max_wrong_voice", 0.15):
                break
        stamp.write_text(digest)

    model = whisper()
    raw_total = sum(seconds(work / f"chat{n}.raw.wav") for n in range(1, len(s.chats) + 1))
    up = cfg.get("pitch_up", 1.0)                 # raises pitch and speed together (the hit Shorts run ~1.2x, +3 semitones)
    speed = round(min(cfg["max_speed"], max(1.0, cfg["target_wps"] / (s.words / raw_total) / up)), 3)
    print(f"{s.words} words in {raw_total:.1f} s = {s.words / raw_total:.2f} w/s, pitch-raised {up}x, then sped up {speed}x", flush=True)
    timeline, parts, t = [], [], 0.0
    for n, chat in enumerate(s.chats, 1):
        raw, cut = work / f"chat{n}.raw.wav", work / f"chat{n}.wav"
        # lead-in silence off, long pauses down to `pause_trim` s (0 = keep them), then the speed-up (pitch kept). A step
        # set to 1.0 / 0 is skipped, not run at "no change": the stretch itself colours the voice (2026-12-07).
        af = ["silenceremove=start_periods=1:start_threshold=-45dB" + (
            f":stop_periods=-1:stop_duration={cfg['pause_trim']}:stop_threshold=-45dB" if cfg.get("pause_trim", 0.28) else "")]
        if speed > 1.0:
            af.append(f"rubberband=tempo={speed}:window={cfg.get('stretch_window', 'short')}")
        if up != 1.0:
            af.append(f"asetrate={RATE * up:.0f},aresample={RATE}")
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(raw), "-af", ",".join(af), "-ar", str(RATE), str(cut)], check=True)
        print(f"chat {n}: timing", flush=True)
        spans = line_starts(cut, chat, model)
        last = n == len(s.chats)
        pitch_lines(cut, spans, list(line_starts.said_end), chat.lines, people)
        spans, saids = add_beats(cut, spans, list(line_starts.said_end), chat.lines, cfg.get("boom_beat", 0.0), last)
        for (a, b), said, ln in zip(spans, saids, chat.lines):
            timeline.append({"said_end": round(t + said, 3), "chat": n - 1, "side": ln.side, "who": ln.who, "text": ln.text, "image": ln.image,
                             "image_after": ln.image_after, "boom": ln.boom, "start": round(t + a, 3), "end": round(t + b, 3)})
        parts.append(cut)
        t += seconds(cut) + cfg["chat_gap"]
    check_voices(work, timeline, people, s)
    inputs = [x for p in parts for x in ("-i", str(p))]
    pads = "".join(f"[{i}:a]apad=pad_dur={cfg['chat_gap']}[p{i}];" for i in range(len(parts)))
    joined = "".join(f"[p{i}]" for i in range(len(parts)))
    subprocess.run(["ffmpeg", "-v", "error", "-y", *inputs, "-filter_complex",
                    f"{pads}{joined}concat=n={len(parts)}:v=0:a=1,loudnorm=I={cfg['loudness_lufs']}:TP=-1.5:LRA=11[a]",
                    "-map", "[a]", "-ar", "48000", str(work / "voice.wav")], check=True)
    (work / "timeline.json").write_text(json.dumps({"title": s.title, "seconds": round(t, 2), "chats": [c.contact for c in s.chats],
                                                    "lines": timeline}, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"voice.wav {t:.1f} s, {s.words / t:.2f} words a second", flush=True)


if __name__ == "__main__":
    main()
