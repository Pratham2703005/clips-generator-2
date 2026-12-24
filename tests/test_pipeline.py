"""Fast tests for faults that once reached a finished Short.   python -m pytest -q tests"""
import json
import random
import subprocess
import sys
import tomllib
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
for d in (".", "tools/voice-maker", "tools/story-doctor", "tools/image-maker", "tools/background-maker", "tools/chat-renderer", "tools/daily", "tools/footage-fetcher"):
    sys.path.insert(0, str(ROOT / d))
import check  # noqa: E402
import cut_clips  # noqa: E402
import fetch  # noqa: E402
import make_bg  # noqa: E402
import make_image  # noqa: E402
import solo  # noqa: E402
import story as st  # noqa: E402


def write(tmp: Path, text: str) -> Path:
    (tmp / "script.txt").write_text(text, encoding="utf-8")
    return tmp


HEAD = "title: T\nchat: Ex | me: tyler | them: vanessa\n"


def test_tags_are_spoken_not_shown(tmp_path):
    ln = st.load(write(tmp_path, HEAD + "them (cruel): [beat] <laugh> You lost, loser. [boom]\n")).chats[0].lines[0]
    assert (ln.text, ln.spoken, ln.boom, ln.beat) == ("You lost, loser.", "<laugh> You lost, loser.", True, True)


def test_numbers_match_however_they_are_written():
    assert solo.tokens("$20,000!") == solo.tokens("TWENTY THOUSAND!") == ["twenty", "thousand"]
    assert solo.tokens("911") == ["nine", "hundred", "eleven"]


def test_a_cut_sits_in_the_long_silence_not_in_a_closing_consonant():
    env = np.concatenate([np.full(400, 0.3), np.full(60, 0.0001), np.full(100, 0.3), np.full(3000, 0.001), np.full(400, 0.3)])
    assert 560 < solo.widest_quiet(env, 0, len(env)) < 3560


def test_callback_finds_returned_words():
    s = st.load(next((ROOT / "stories").glob("*-storage")))
    assert "all sales final" in check.callback([ln for c in s.chats for ln in c.lines])


def test_pictures_refuse_words_faces_and_missing_proof():
    script = "me: LOOK AT THE POOL! [img: pool.jpg]"
    assert not make_image.problems("pool", {"shows": "a car in a pool", "proof": "look at the pool"}, script)
    assert make_image.problems("pool", {"shows": "a sign that says hi", "proof": "look at the pool"}, script)
    assert make_image.problems("pool", {"shows": "a woman by a pool", "proof": "look at the pool"}, script)
    assert make_image.problems("pool", {"shows": "a car in a pool"}, script)
    assert make_image.problems("pool", {"shows": "a pool, no car", "proof": "look at the pool"}, script)
    assert not any(w in " ".join([make_image.BASE, *make_image.SNAPS.values()]) for w in ("chat", "phone", "app "))      # they draw buttons


def test_background_prefers_a_view():
    index = {"a": [{"low": 10}] * 10, "b": [{"low": 60}] * 10}
    assert make_bg.view(index, ("b", 1.0, 4.0)) > make_bg.view(index, ("a", 1.0, 4.0))


def test_no_bubble_is_cut_off_after_a_picture(tmp_path):
    """2026-12-23: in every Short so far the line after a picture ran out of the panel's bottom edge."""
    from PIL import Image
    folder, work = tmp_path / "zz-clip-test", ROOT / "work" / "zz-clip-test"
    (folder / "images").mkdir(parents=True)
    Image.new("RGB", (768, 1024), "#884422").save(folder / "images" / "p.jpg")
    work.mkdir(parents=True, exist_ok=True)
    say = ["Never seen it in my life, babe, I promise you.", "Then why is it empty in the sink with YOUR fork in it?",
           "Okay, do not freak out, but a raccoon got in here.", "A raccoon opened the fridge and used a fork?"]
    lines = [{"said_end": i + .9, "chat": 0, "side": "me" if i % 2 else "them", "who": "x", "text": t, "image": "p.jpg" if i == 1 else "",
              "image_after": False, "boom": False, "start": float(i), "end": i + 1.0} for i, t in enumerate(say)]
    (work / "timeline.json").write_text(json.dumps({"seconds": 4.0, "chats": ["Babe"], "lines": lines}))
    subprocess.run([sys.executable, str(ROOT / "tools/chat-renderer/render_chat.py"), str(folder)], check=True, capture_output=True)
    for f in (work / "chat").glob("*.png"):
        im = Image.open(f)
        assert im.getchannel("A").crop((0, im.height - 8, im.width, im.height)).getextrema()[1] == 0, f"{f.name} touches the bottom edge"


def test_bubbles_lose_nothing():
    """A closing quote and words after the last full stop used to vanish from the screen (maid, 2026-12-23)."""
    for text in ('I did! I said, "Text her, she\'s cleaning the mansion for us!"',
                 'Your receipt says "All sales final. Don\'t text me, loser."',
                 "Hello there. Mrs. Whitmore, I was only kidding! And one more thing", "...That was your MOM who read all of it?!"):
        got = st.bubbles(text)
        assert " ".join(got).replace(" ", "") == text.replace(" ", ""), got
        assert all(b.count('"') % 2 == 0 for b in got), got
        assert not any(b.endswith("Mrs.") for b in got)


def test_a_floor_is_only_used_when_nothing_better_is_left():
    cfg = {"min_cut": 2.0, "max_cut": 3.0, "best_of": 4, "avoid_gap": 3.0, "min_view": 50}
    index = {"sky": [{"low": 80}] * 40, "city": [{"low": 70}] * 40, "floor": [{"low": 20}] * 400}
    import random
    cuts = make_bg.pick_cuts({"sky": [(0, 40)], "city": [(0, 40)], "floor": [(0, 400)]}, 30, cfg, [], random.Random(1), index)
    assert {c[0] for c in cuts} == {"sky", "city"}


def test_the_footage_lasts_for_months_of_shorts():
    """2026-12-24: a Short got the kind "ski" (one long video, one of 19 s) and found no cut. Every kind, any length, in a row."""
    root = Path(make_bg.HERE)
    cfg = tomllib.loads((root / "config.toml").read_text(encoding="utf-8"))
    index, clips = (json.loads((root / cfg[k]).resolve().read_text(encoding="utf-8")) for k in ("index", "clips"))
    runs: dict = {}
    for v, a, b in clips.values():
        runs.setdefault(v, []).append((a, b))
    rng, history, kinds = random.Random(4), [], []
    for n in range(60):
        total = rng.uniform(55, 110)
        kind, cuts = make_bg.choose(runs, total, cfg, history, rng, index)
        assert abs(sum(b - a for _, a, b in cuts) - total) < 0.5
        assert all(any(v == x and a >= s and b <= e + 0.01 for x, s, e in clips.values()) for v, a, b in cuts)
        history.append({"story": str(n), "cuts": cuts})
        kinds.append(kind)
    assert set(kinds) == set(cfg["use_kinds"])


def test_a_kind_that_is_too_small_does_not_cost_the_day():
    cfg = {"min_cut": 2.0, "max_cut": 4.0, "best_of": 3, "min_view": 50, "avoid_gap": 3.0, "avoid_last": 20, "kinds": {"ski": ["s"]}}
    index = {v: [{"low": 90}] * 200 for v in ("s", "p", "q")}
    kind, cuts = make_bg.choose({"s": [(0, 9)], "p": [(0, 150)], "q": [(0, 150)]}, 60, cfg,
                                [{"story": "x", "cuts": [["p", 0, 50]]}], random.Random(1), index)
    assert kind.startswith("mixed") and {"p", "q"} <= {c[0] for c in cuts}


def test_deleted_raw_videos_are_not_downloaded_again(tmp_path):
    seen = {v: {"file": f"{v}.mp4"} for v in ("cut", "here", "again")} | {"new": {"file": None}}
    (tmp_path / "here.mp4").touch()
    todo = [(v, 1440) for v in seen]
    assert fetch.wanted(todo, seen, tmp_path, {"cut": 1, "here": 1, "again": 1}, ["again"]) == [("again", 1440), ("new", 1440)]


def test_a_clip_can_be_trimmed_when_the_raw_video_is_gone(tmp_path):
    (tmp_path / "v-10.mp4").touch()
    old = {"v-10.mp4": ["v", 10, 20]}
    assert cut_clips.source("v", 12, 16, tmp_path / "v.webm", old, tmp_path) == (tmp_path / "v-10.mp4", 2)
    with pytest.raises(SystemExit):
        cut_clips.source("v", 8, 12, tmp_path / "v.webm", old, tmp_path)


def test_fast_and_slow_takes_come_to_one_speed():
    cfg = {"solo_max_speed": 1.25, "solo_min_speed": 0.88, "talk_wps": 4.3}
    assert solo.speed_for(4.3, cfg) == 1 and solo.speed_for(2.0, cfg) == 1.25 and solo.speed_for(5.0, cfg) == 0.88
    assert 1 < solo.speed_for(3.9, cfg) < 1.25


def test_another_spelling_is_not_a_bad_recording():
    assert solo.sounds_same("grey", "gray") and solo.sounds_same("ok bye", "okay bye")
    assert not solo.sounds_same("grey", "") and not solo.sounds_same("grey", "great day") and not solo.sounds_same("i sold it", "goodbye")


def test_every_sound_a_short_uses_is_there(tmp_path):
    from make_short import ROOT
    assert len(list((ROOT / "public" / "music").glob("bed*.flac"))) == 4
    assert all((ROOT / "public" / "sfx" / f"{n}.wav").is_file() for n in ("send", "receive", "hit", "switch", "boom", *(f"intro{i}" for i in (1, 3, 4, 5, 6, 8))))
    sys.path.insert(0, str(ROOT / "tools" / "sound-maker"))
    import make_sounds
    make_sounds.save(tmp_path / "bed9.flac", make_sounds.noise(0.2), 0.8)
    assert [f.name for f in tmp_path.iterdir()] == ["bed9.flac"] and (tmp_path / "bed9.flac").read_bytes()[:4] == b"fLaC"
