"""Which story is posted today.

  python tools/daily/story_queue.py            -> story=<folder> and post=yes|no for the workflow (GITHUB_OUTPUT), or on screen
  python tools/daily/story_queue.py --plan     the next days, one per line
  python tools/daily/story_queue.py --force    today's story even if today was posted (tests)

The queue is the folders stories/NNN-name in order. A story with a `day:` line waits for that date and takes it; one whose date
went by unposted comes last. A day that was posted only half (Instagram up, YouTube failed) keeps its story, so the next run
finishes it.
"""
from __future__ import annotations

import os
import re
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as c  # noqa: E402


def stories(root: Path) -> list[tuple[str, str]]:
    """(folder, its date or "")."""
    out = []
    for d in sorted(p for p in (root / "stories").iterdir() if re.match(r"\d{3}-", p.name) and (p / "script.txt").is_file()):
        m = re.search(r"(?m)^day:\s*(\S+)", (d / "script.txt").read_text(encoding="utf-8"))
        out.append((d.name, m.group(1) if m else ""))
    return out


def choose(day: str, every: list[tuple[str, str]], posts: list[dict]) -> str:
    """The story for `day`, "" when the queue is empty."""
    if (row := next((r for r in posts if r["day"] == day), None)):
        return row["story"]
    used = {r["story"] for r in posts}
    free = [(n, d) for n, d in every if n not in used]
    return next((n for n, d in free if d == day), "") or next((n for n, d in free if not d), "") or next((n for n, d in free if d < day), "")


def done(row: dict) -> bool:
    return all(row.get(f"{p}_id") for p in c.platforms())


def plan(day: str, every: list[tuple[str, str]], posts: list[dict]) -> list[tuple[str, str]]:
    """What each day from `day` on will get, until the queue is empty."""
    out, posts, d = [], list(posts), date.fromisoformat(day)
    while story := choose(d.isoformat(), every, posts):
        out.append((d.isoformat(), story))
        posts = [r for r in posts if r["day"] != d.isoformat()] + [{"day": d.isoformat(), "story": story}]
        d += timedelta(days=1)
    return out


def main() -> None:
    day, every, posts = c.today(), stories(c.ROOT), c.read("posts")
    if "--plan" in sys.argv:
        for d, s in plan(day, every, posts):
            print(d, s)
        return
    story = choose(day, every, posts)
    post = bool(story) and ("--force" in sys.argv or not done(c.posted(day)))
    lines = [f"day={day}", f"story={story}", f"post={'yes' if post else 'no'}",
             *(f"{p}={'yes' if p in c.platforms() else 'no'}" for p in ("instagram", "youtube"))]
    print("\n".join(lines))
    if not story:
        print("::error::no story left in stories/: write new ones")
    if f := os.environ.get("GITHUB_OUTPUT"):
        with open(f, "a", encoding="utf-8") as h:
            h.write("\n".join(lines) + "\n")
    if not story:
        sys.exit(1)


if __name__ == "__main__":
    main()
