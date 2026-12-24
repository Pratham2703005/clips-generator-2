"""New stories from a batch file, and the posting order."""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools/story-doctor"))
import batch  # noqa: E402

FILE = '''=== ghost
title: T
chat: A | me: tyler | them: vanessa
them (cold): [img: car.jpg] That CAR is mine.
--- images
car | day | A red car | CAR is mine
car2 | night | The car again | mine | car
'''


@pytest.fixture
def desk(tmp_path):
    for n in ("001-a", "002-b", "003-c"):
        (tmp_path / "stories" / n).mkdir(parents=True)
        (tmp_path / "stories" / n / "script.txt").write_text(n)
    (tmp_path / "work" / "002-b").mkdir(parents=True)
    (tmp_path / "content").mkdir()
    (tmp_path / "content" / "posts.json").write_text(json.dumps([{"day": "2027-01-01", "story": "001-a"}]))
    return tmp_path


def names(root):
    return sorted(d.name for d in (root / "stories").iterdir())


def test_a_batch_becomes_numbered_folders_with_a_picture_plan(desk):
    f = desk / "march.txt"
    f.write_text(FILE)
    bad = batch.add(desk, f)
    folder = desk / "stories" / "004-ghost"
    plan = batch.tomllib.loads((folder / "images.toml").read_text())
    assert list(bad) == ["004-ghost"] and plan["car2"]["same"] == "car" and plan["car"]["snap"] == "day"
    assert any("no line shows it" in w for w in bad["004-ghost"]), "a planned picture nobody shows is reported"
    batch.add(desk, f)
    assert names(desk).count("004-ghost") == 1 and len(names(desk)) == 4, "the same name again replaces the story"


def test_order_never_touches_a_posted_story(desk):
    assert batch.order(desk, ["c"]) == ["002-c", "003-b"]
    assert names(desk) == ["001-a", "002-c", "003-b"]
    assert (desk / "stories/003-b/script.txt").read_text() == "002-b" and (desk / "work/003-b").is_dir()
    with pytest.raises(SystemExit):
        batch.order(desk, ["a"])
    with pytest.raises(SystemExit):
        batch.order(desk, ["c", "c"])
    assert names(desk) == ["001-a", "002-c", "003-b"]
