"""Reads a story folder (stories/<name>/script.txt + images/) and the cast (characters.toml).

  title: THE TITLE
  day: 2027-02-14               optional: this story waits for that date (tools/daily/story_queue.py)
  chat: Contact name | me: <character> | them: <character>     a new chat; the panel resets. "me" owns the phone
  me (delivery, how to say it): the text
  them: text [img: file.png]      an image before the text shows first, after the text it lands once the line is said
  [boom] after a punchline = a heavy hit; [beat] before a line = a short silence; <laugh> <sigh> <gasp> <scoff> <sob>
  <whispers> <short pause>... are acted by the voice and never shown.
"""
from __future__ import annotations

import json
import re
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent


@dataclass
class Line:
    side: str            # "me" (right) or "them" (left)
    who: str             # character id
    text: str
    delivery: str = ""
    image: str = ""
    image_after: bool = False
    boom: bool = False          # [boom]: a heavy hit under this punchline
    spoken: str = ""            # the text with its <laugh>, <sigh>, <gasp>... for the voice; the bubble shows `text`
    beat: bool = False          # [beat]: a silence before this line, so a reveal can breathe


@dataclass
class Chat:
    contact: str
    me: str
    them: str
    lines: list[Line] = field(default_factory=list)


@dataclass
class Story:
    folder: Path
    title: str
    chats: list[Chat]
    day: str = ""                    # YYYY-MM-DD: only for a story that belongs to one date (Christmas, Valentine's)

    @property
    def words(self) -> int:
        return sum(len(ln.text.split()) for c in self.chats for ln in c.lines)


def bubbles(text: str) -> list[str]:
    """The bubbles of one line: one per sentence, a short line stays whole. Nothing may get lost: the old splitter threw away
    a closing quote mark and any words after the last full stop (2026-12-23). A quote and "Mrs. Whitmore" stay together."""
    if len(text.split()) <= 7:
        return [text]
    out: list[str] = []
    for part in re.findall(r"""[^.!?]+(?:[.!?]+["'”’)]*|$)|[.!?]+["'”’)]*""", text):
        if out and (re.search(r"\b(?:Mr|Mrs|Ms|Dr|St)\.$", out[-1]) or out[-1].count('"') % 2 or not re.search(r"\w", out[-1])):
            out[-1] += part
        else:
            out.append(part)
    return [b.strip() for b in out if b.strip()]


def cast() -> dict[str, dict]:
    d = tomllib.loads((ROOT / "characters.toml").read_text(encoding="utf-8"))
    return d["core"]


# Living things an AI picture can't draw the same way twice. "retriever's paw prints" is not the dog itself.
LIVING = {"dog": r"dogs?|pupp(?:y|ies)|retrievers?|labradors?|poodles?|terriers?|huskies|husky|corgis?|beagles?",
          "cat": r"cats?|kittens?|kitty", "bird": r"birds?|parrots?", "small pet": r"hamsters?|rabbits?|bunn(?:y|ies)|guinea pigs?",
          "person": r"man|men|woman|women|person|people|boy|girl|guy|baby|child|kid|grandma|grandpa"}


def same_subject(folder: Path, images: list[str]) -> str:
    """The same pet or person in two AI pictures of one story never looks the same (2026-12-07: Biscuit was a different
    dog in biscuit.jpg and staring.jpg; user: show it only once). Things are fine; anything alive gets one picture."""
    src = folder / "images" / "sources.json"
    if not src.is_file():
        return ""
    rec = json.loads(src.read_text(encoding="utf-8"))
    seen: dict[str, str] = {}
    for img in dict.fromkeys(images):
        r = rec.get(img, {})
        if r.get("source") != "ai" or r.get("same"):          # `same`: drawn from the other picture, so it is the same one
            continue
        text = re.sub(r"\bno (?:people|faces?|person)\b", "", r.get("prompt", "").split(". Amateur iPhone photo")[0].split(". Casual smartphone photo")[0], flags=re.I)
        for kind, pat in LIVING.items():
            if re.search(rf"\b(?:{pat})\b(?!'s)", text, re.I):
                if kind in seen:
                    return (f"the same {kind} would be in two AI pictures ({seen[kind]}, {img}) and won't look the same: "
                            "show it in one picture only, give the other line a picture of a thing or none")
                seen[kind] = img
    return ""


def load(folder: Path) -> Story:
    folder = Path(folder)
    people, title, day, chats, bad = cast(), "", "", [], []
    for n, raw in enumerate((folder / "script.txt").read_text(encoding="utf-8").splitlines(), 1):
        t = raw.strip()
        if not t or t.startswith("#"):
            continue
        if m := re.match(r"(?i)^title:\s*(.+)$", t):
            title = m.group(1)
        elif m := re.match(r"^day:\s*(\d{4}-\d\d-\d\d)$", t):
            day = m.group(1)
        elif m := re.match(r"(?i)^chat:\s*(.+?)\s*\|\s*me:\s*(\w+)\s*\|\s*them:\s*(\w+)$", t):
            chats.append(Chat(*m.groups()))
            bad += [f"line {n}: unknown character {c!r}" for c in m.groups()[1:] if c not in people]
        elif (m := re.match(r"^(me|them)\s*(?:\(([^()]*)\))?\s*:\s*(.+)$", t)) and chats:
            side, delivery, text = m.group(1), m.group(2) or "", m.group(3)
            boom = "[boom]" in text
            beat = "[beat]" in text
            text = text.replace("[boom]", "").replace("[beat]", "").strip()
            image, after = "", False
            if i := re.search(r"\[img:\s*(\S+)\s*\]", text):
                image, after = i.group(1), i.start() > 0
                text = (text[:i.start()] + text[i.end():]).strip()
            shown = re.sub(r"\s+", " ", re.sub(r"<[a-z ]+>", "", text)).strip()
            chats[-1].lines.append(Line(side, getattr(chats[-1], side), shown, delivery, image, after, boom, re.sub(r"\s+", " ", text), beat))
        else:
            bad.append(f"line {n}: can't read {t!r}")
    if bad or not title or not chats:
        sys.exit(f"{folder.name}: " + "; ".join(bad or ["no title or no chat"]))
    if clash := same_subject(folder, [ln.image for c in chats for ln in c.lines if ln.image]):
        sys.exit(f"{folder.name}: {clash}")
    for c in chats:  # a picture after the text of a chat's last line lands just as the chat closes: ~0.5 s on screen
        if c.lines and c.lines[-1].image_after:  # (2026-12-07, staring.jpg); show it with the line instead
            c.lines[-1].image_after = False
    return Story(folder, title, chats, day)
