"""One story folder in, one Short out.

  python make_short.py stories/001-porsche                  -> work/001-porsche/short.mp4 + description.txt
  python make_short.py stories/001-porsche --keep-bg        (same background again: only the chat or the sound changed)

voice-maker -> background-maker -> chat-renderer -> this puts them together. Gemini takes are reused unless the script changed.
"""
from __future__ import annotations

import argparse
import json
import random
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent
TAIL = 0.8          # seconds after the last word: the hits cut out on the punchline, so the Short loops before a thumb moves
SEND_DB, RECEIVE_DB, HIT_DB, SWITCH_DB, MUSIC_DB, INTRO_DB, BOOM_DB = -15, -15, -9, -16, -15, -7, -9


def run(*cmd: str) -> None:
    print(">", " ".join(Path(c).name if "/" in c or "\\" in c else c for c in cmd[1:]), flush=True)
    subprocess.run([str(c) for c in cmd], check=True, cwd=ROOT)


def encoder() -> list[str]:
    """Intel's hardware encoder where there is one (this PC), libx264 elsewhere (the cloud)."""
    ok = subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=s=256x256:d=0.1", "-c:v", "h264_qsv", "-f", "null", "-"],
                        capture_output=True).returncode == 0
    return ["-c:v", "h264_qsv", "-global_quality", "21", "-preset", "slower", "-maxrate", "16M", "-bufsize", "32M"] if ok else \
        ["-c:v", "libx264", "-preset", "medium", "-crf", "20", "-maxrate", "16M", "-bufsize", "32M"]


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("story", type=Path)
    p.add_argument("--keep-bg", action="store_true")
    a = p.parse_args()
    work = ROOT / "work" / a.story.name
    work.mkdir(parents=True, exist_ok=True)
    run(sys.executable, "tools/story-doctor/check.py", str(a.story))
    if (ROOT / a.story / "images.toml").is_file() and (ROOT / "models" / "sd").is_dir():    # pictures are made at home, not in the cloud
        run(sys.executable, "tools/image-maker/make_image.py", str(a.story))
    run(sys.executable, "tools/voice-maker/make_voice.py", str(a.story))
    tl_file = work / "timeline.json"
    tl = json.loads(tl_file.read_text(encoding="utf-8"))
    total = round(tl["seconds"] + TAIL, 2)
    tl_file.write_text(json.dumps({**tl, "seconds": total}, indent=1, ensure_ascii=False), encoding="utf-8")
    side = [[sys.executable, "tools/chat-renderer/render_chat.py", str(a.story)]]          # these two don't need each other
    if not (a.keep_bg and (work / "bg.mp4").is_file()):
        side.append([sys.executable, "tools/background-maker/make_bg.py", str(work), str(total)])
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(lambda c: run(*c), side))

    snd = json.loads((work / "pops.json").read_text(encoding="utf-8"))
    sw = snd["switches"]
    by = {"send": [], "receive": [], "hit": [], "boom": []}
    for p_ in snd["pops"]:
        if p_.get("boom"):            # the punchline lands at the end of the line: the boom follows the last word
            by["boom"].append(max(p_["t"], p_["end"] + 0.05))
        if p_.get("boom") and p_["t"] in sw:
            continue
        if p_["t"] not in sw:
            by["hit" if p_["image"] else "send" if p_["side"] == "me" else "receive"].append(p_["t"])
    # one opening hit per story, the same on re-renders; 2 (swish-pop) and 7 (low swell) were too soft to open on (2026-12-05)
    intro = f"public/sfx/intro{random.Random(a.story.name).choice([1, 3, 4, 5, 6, 8])}.wav"
    music = random.Random(a.story.name + " music").choice(sorted((ROOT / "public" / "music").glob("bed*.flac")))
    # the music stops for the silence before a [beat] line and stays out until it is said: the ear knows something is coming
    holes = "+".join(f"between(t,{ln['start'] - ln['beat']:.2f},{ln['end']:.2f})" for ln in tl["lines"] if ln.get("beat")) or "0"
    f = ["[1:v]fps=60,format=rgba[chat]", "[0:v][chat]overlay=0:0:format=auto,format=yuv420p[v]", f"[2:a]apad=whole_dur={total},asplit=2[voice][key]",
         # the music sits under the voices and drops further while somebody speaks; it fades over the last word
         f"[7:a]volume={MUSIC_DB}dB,volume='if({holes},0,1)':eval=frame,atrim=0:{total},afade=t=out:st={total - 0.6}:d=0.6[m0]",
         "[m0][key]sidechaincompress=threshold=0.05:ratio=3:attack=15:release=220[music]"]
    mix = ["[voice]", "[music]"]
    for src, db, times, tag in ((3, SEND_DB, by["send"], "s"), (4, RECEIVE_DB, by["receive"], "r"), (5, HIT_DB, by["hit"], "h"),
                                (6, SWITCH_DB, [max(0, t - 0.2) for t in sw], "w"), (8, INTRO_DB, [0.0], "i"),
                                (9, BOOM_DB, by["boom"], "b")):
        if times:
            f.append(f"[{src}:a]highpass=f=48,volume={db}dB,asplit={len(times)}" + "".join(f"[{tag}{i}]" for i in range(len(times))))
            f += [f"[{tag}{i}]adelay={int(t * 1000)}:all=1[{tag}{i}d]" for i, t in enumerate(times)]
            mix += [f"[{tag}{i}d]" for i in range(len(times))]
    f.append("".join(mix) + f"amix=inputs={len(mix)}:normalize=0:duration=first,alimiter=limit=0.87:level=0[a]")
    print("> putting it together", flush=True)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(work / "bg.mp4"), "-f", "concat", "-safe", "0", "-i", str(work / "chat" / "chat.ffconcat"),
                    "-i", str(work / "voice.wav"), *(x for n in ("send", "receive", "hit", "switch") for x in ("-i", f"public/sfx/{n}.wav")), "-i", str(music),
                    "-i", intro, "-i", "public/sfx/boom.wav",
                    "-filter_complex", ";".join(f), "-map", "[v]", "-map", "[a]", "-t", str(total), *encoder(),
                    "-c:a", "aac", "-b:a", "192k",
                    "-movflags", "+faststart", str(work / "short.mp4")], check=True, cwd=ROOT)
    credits = json.loads((work / "bg.json").read_text(encoding="utf-8"))["credits"]
    pics = ROOT / a.story / "images" / "sources.json"
    made = "AI voices"
    if pics.is_file():
        used = {ln["image"] for ln in tl["lines"] if ln["image"]}
        rec = {n: r for n, r in json.loads(pics.read_text(encoding="utf-8")).items() if n in used}
        if any(r.get("source") == "ai" for r in rec.values()):   # tools/image-maker: say so (YouTube asks for it)
            made = "AI voices and AI-generated pictures"
        credits += ["", "Pictures:"] + list(dict.fromkeys(   # one line for several AI pictures made the same way
            f"{r['title']} by {r['creator']} ({r['foreign_landing_url']}), {r['license'].upper()} {r['license_version'] or ''}".strip()
            for r in rec.values()))
    (work / "description.txt").write_text(tl["title"] + f"\n\nFictional story, {made}. Background footage "
                                           "(CC BY, https://creativecommons.org/licenses/by/3.0/):\n" + "\n".join(credits) + "\n", encoding="utf-8")
    print(f"{work / 'short.mp4'}: {total} s, {(work / 'short.mp4').stat().st_size / 1e6:.0f} MB")


if __name__ == "__main__":
    main()
