"""Every queued story is ready to be made without anyone looking: rules, voices, pictures, emoji, dates."""
import json
import sys
import tomllib
from datetime import date
from pathlib import Path

import pytest
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
for d in (".", "tools/story-doctor", "tools/image-maker", "tools/chat-renderer", "tools/daily"):
    sys.path.insert(0, str(ROOT / d))
import check  # noqa: E402
import common  # noqa: E402
import make_image  # noqa: E402
import render_chat  # noqa: E402
import story as st  # noqa: E402
import story_queue  # noqa: E402

QUEUE = story_queue.stories(ROOT)
NAMES = [n for n, _ in QUEUE]


@pytest.mark.parametrize("name", NAMES)
def test_story_is_ready(name):
    folder = ROOT / "stories" / name
    err, warn, back = check.check(folder)
    assert not err and not warn and back
    s, text = st.load(folder), (folder / "script.txt").read_text(encoding="utf-8")
    plan = tomllib.loads((folder / "images.toml").read_text(encoding="utf-8"))
    assert not [p for n, pic in plan.items() for p in make_image.problems(n, pic, text)]
    used = [ln.image for c in s.chats for ln in c.lines if ln.image]
    assert len(used) >= 2 and {Path(u).stem for u in used} == set(plan)
    sources = json.loads((folder / "images" / "sources.json").read_text(encoding="utf-8"))
    for u in used:
        with Image.open(folder / "images" / u) as im:
            assert min(im.size) >= 600
        assert sources[u]["license"], f"{u}: where is it from?"


def test_every_voice_is_a_designed_one():
    book = json.loads((ROOT / "voices.json").read_text(encoding="utf-8"))
    cast = {ln.who for n in NAMES for c in st.load(ROOT / "stories" / n).chats for ln in c.lines}
    assert not [w for w in cast if not book.get(w, {}).get("voice")]


def test_a_story_fits_the_free_voice_quota():
    """10 requests a day per model, one per character: room for a second take of everyone."""
    for n in NAMES:
        assert len({ln.who for c in st.load(ROOT / "stories" / n).chats for ln in c.lines}) <= 4, n


def test_every_emoji_has_its_picture():
    for n in NAMES:
        s = st.load(ROOT / "stories" / n)
        for t in [c.contact for c in s.chats] + [ln.text for c in s.chats for ln in c.lines]:
            assert "\u200d" not in t, f"{n}: a joined emoji shows as two"
            for ch in filter(render_chat.EMOJI.match, t.replace("\ufe0f", "")):
                assert (ROOT / "public/fonts/emoji" / f"{ord(ch):x}.png").is_file(), f"{n}: {ch}"


def test_titles_are_different_and_fit_youtube():
    titles = [common.texts(n, ["A by B (https://x), CC BY"])["title"] for n in NAMES]
    assert len(set(titles)) == len(titles) and max(map(len, titles)) <= 100


def test_dates_are_real_and_taken_once():
    days = [d for _, d in QUEUE if d]
    assert len(set(days)) == len(days) and all(date.fromisoformat(d) for d in days)


def test_numbers_are_unique():
    assert len({n[:3] for n in NAMES}) == len(NAMES)
