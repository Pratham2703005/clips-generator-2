"""Does a script have what the 5-13M view Shorts have? Runs before every render (make_short.py); errors stop it.

  python tools/story-doctor/check.py stories/porsche            the measurable rules
  python tools/story-doctor/check.py stories/porsche --cold     plus a viewer who has never seen it (Gemini text, free)

--cold is for finding lines that confuse or drag. Its 0-10 is worth nothing: on 2026-12-23 it gave a real 10.4M hit 4, a 5.9M hit
6, and two 0.14M flops 4 and 2. Never drop or keep a story because of that number.

What the numbers come from (2026-12-23, @Dozzektext, 222 Shorts, median 845k views; transcripts of its best and worst):
  HITS (4-13M)   somebody is insulted, accused, robbed or dumped in line 1 by a person who is sure of winning; that person
                 keeps bragging; a bet, money, a car, a house or a wedding is on the table; then their OWN words or lie
                 come back and cost them everything. "The scammer got scammed" 10.4M, "I'll bet my car on it" 13.4M,
                 the woman who sues her rescuer 10.0M, the bride who marries for money and finds an Uber driver 5.9M.
  FLOPS (0.1M)   nobody to hate and nothing to lose: dad turns up at a date, a friend has a confession, a prank call.
                 Our duck, kevin and biscuit were this kind: sweet, embarrassing, no villain.
So: 1 a villain in line 1. 2 a stake with a number or a thing you can photograph. 3 the brag that will be returned, word for
word. 4 a picture that proves the turn. 5 the villain begging. 6 a last line under 14 words, and out.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools" / "voice-maker"))
import story as st  # noqa: E402

SMALL = set("a an the and or but so to of in on at for with is are was were be been it its it's i i'm you you're your my me we he she "
            "they his her him them this that that's what who how why when where do does did don't not no yes oh okay just like have has "
            "had get got can can't will would there here all one now up out if as from about".split())


def words(t: str) -> list[str]:
    return re.findall(r"[a-z']+", t.lower())


def callback(lines: list) -> str:
    """The longest run of words the winner hands back in the last third that the other side said before (or the same words
    returned by whoever is on top now). Runs of small words don't count."""
    cut, best = int(len(lines) * 0.6), ""
    for late in lines[cut:]:
        w = words(late.text)
        for early in lines[:cut]:
            if early.who == late.who:
                continue
            e = " " + " ".join(words(early.text)) + " "
            for n in range(min(7, len(w)), 1, -1):
                for i in range(len(w) - n + 1):
                    run = w[i:i + n]
                    if sum(x not in SMALL for x in run) >= 2 and f" {' '.join(run)} " in e and n > len(best.split()):
                        best = " ".join(run)
    return best


def check(folder: Path) -> tuple[list[str], list[str], str]:
    s = st.load(folder)
    lines = [ln for c in s.chats for ln in c.lines]
    book = ROOT / "voices.json"
    voices, people = json.loads(book.read_text(encoding="utf-8")) if book.is_file() else {}, st.cast()
    err, warn = [], []
    n = [len(ln.text.split()) for ln in lines]
    if n[0] > 14:
        err.append(f"line 1 has {n[0]} words; the hook has to land in 3 seconds (14 at most)")
    if n[-1] > 14 and len(re.findall(r"[.!?]+", lines[-1].text)) < 3:
        warn.append(f"the last line has {n[-1]} words; the twist wants one short breath")
    if not lines[-1].boom:
        warn.append("the last line has no [boom]")
    if not 190 <= s.words <= 420:
        warn.append(f"{s.words} words; hits run 53-104 s, which is about 200-420 of our words")
    if long := [ln.text[:50] for ln, k in zip(lines, n) if k > 24]:
        warn.append(f"lines too long to read while listening: {long}")
    back = callback(lines)
    if not back:
        warn.append("nobody's own words come back at them: the strongest thing the hits share")
    if not 3 <= len(s.chats) <= 5:
        warn.append(f"{len(s.chats)} chats; hits switch 2-4 times (a new chat is a new hook)")
    pics = [i / len(lines) for i, ln in enumerate(lines) if ln.image]
    if not 2 <= len(pics) <= 5:
        warn.append(f"{len(pics)} pictures; 2-4 carry a story")
    elif not any(p > 0.5 for p in pics):
        warn.append("no picture in the second half: the turn wants proof you can see")
    caps = sum(bool(re.search(r"\b[A-Z]{3,}\b", ln.text)) for ln in lines) / len(lines)
    if caps < 0.2:
        warn.append(f"only {caps:.0%} of lines have a shouted word; quiet scripts make quiet acting")
    if (b := sum(ln.boom for ln in lines)) > len(lines) * 0.4:
        warn.append(f"{b} booms in {len(lines)} lines: when everything is a punchline, nothing is")
    if mute := [ln.text[:40] for ln in lines if not ln.delivery]:
        warn.append(f"no delivery written for: {mute}")
    run = 1
    for a, c in zip(lines, lines[1:]):
        run = run + 1 if a.who == c.who else 1
        if run == 4:
            warn.append(f"{a.who} talks 4 bubbles in a row at \"{c.text[:40]}\"")
    import math
    for c in s.chats:
        hz = [voices[w]["hz"] for w in (c.me, c.them)]
        if all(hz) and people[c.me].get("gender") == people[c.them].get("gender") and abs(12 * math.log2(hz[0] / hz[1])) < 2.5:
            warn.append(f"{c.me} and {c.them} are {abs(12 * math.log2(hz[0] / hz[1])):.1f} semitones apart: they may blur into one voice")
    return err, warn, back


COLD = """You scroll YouTube Shorts and are quick to swipe. Below is the script of a text-message Short you have never seen.
Go through it as it would play. Answer in this shape, short and blunt:
SWIPE RISK: the exact lines where you would most likely swipe, and why (or "none").
WHO I HATE / WHO I ROOT FOR: and at which line you knew.
GUESSED EARLY: what you predicted and at which line; was the ending still a surprise?
CONFUSING: anything a viewer would not understand by ear in one pass.
WEAKEST 3 LINES: quote each and give a funnier or sharper replacement of the same length.
SEND IT TO A FRIEND: 0-10, and the one line you would quote to them.

"""


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    folder = Path(sys.argv[1])
    err, warn, back = check(folder)
    print(f"{folder.name}: {len(err)} error(s), {len(warn)} warning(s); comes back at them: \"{back}\"")
    for x in err:
        print("  ERROR", x)
    for x in warn:
        print("  -", x)
    if "--cold" in sys.argv:
        sys.path.insert(0, str(ROOT / "tools" / "ear"))
        import listen
        s = st.load(folder)
        text = "\n".join(f"\n[chat with {c.contact}]\n" + "\n".join(
            f"{'(sends a photo: ' + ln.image + ') ' if ln.image else ''}{ln.who}: {ln.text}" for ln in c.lines) for c in s.chats)
        print(listen.ask(COLD + text, []))
    sys.exit(bool(err))


if __name__ == "__main__":
    main()
