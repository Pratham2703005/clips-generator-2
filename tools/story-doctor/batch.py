"""Many stories at once: one text file in, numbered story folders out, each checked. And the posting order.

  python tools/story-doctor/batch.py march.txt            every story of the file becomes the next free stories/NNN-name
  python tools/story-doctor/batch.py --order order.txt    renumbers the stories that are not posted yet (names in the wanted order)

The file, story after story:

  === ghost-tenant                        the folder's name without its number; an unposted story of that name is replaced
  # one or two lines: who is the villain, what comes back at them, what the last picture proves
  title: HE RENTED OUT GRANDMA'S ROOM
  chat: Landlord | me: linda | them: brad
  them (smug): ...
  --- images
  room | day | What the photo shows, plainly | words of the line it proves
  room2 | night | The same room, empty | words of its line | room        (5th field: the picture it must look like)

--order: names without numbers, separated by spaces or lines; stories left out follow behind in their old order. Not while
make_image.py draws: it would write into the old folder.
"""
from __future__ import annotations

import json
import re
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / d) for d in ("", "tools/story-doctor", "tools/image-maker")]
import check  # noqa: E402
import make_image  # noqa: E402


def posted(root: Path) -> set[str]:
    log = root / "content" / "posts.json"
    return {r["story"] for r in json.loads(log.read_text(encoding="utf-8"))} if log.is_file() else set()


def read(text: str) -> dict[str, tuple[str, str]]:
    """name -> (script.txt, images.toml)"""
    out = {}
    for block in re.split(r"(?m)^=== ", text)[1:]:
        name, rest = block.split("\n", 1)
        script, pics = rest.split("--- images\n")
        plan = []
        for row in pics.strip().splitlines():
            f = [x.strip() for x in row.split("|")]
            if len(f) not in (4, 5):
                sys.exit(f"{name}: a picture needs name | snap | shows | proof (| same): {row}")
            js = [json.dumps(x, ensure_ascii=False) for x in f]
            plan.append(f"[{f[0]}]\nshows = {js[2]}\nsnap = {js[1]}\nproof = {js[3]}\n" + (f"same = {js[4]}\n" if len(f) == 5 else ""))
        out[name.strip()] = script.strip() + "\n", "\n".join(plan)
    return out


def faults(folder: Path) -> list[str]:
    try:
        err, warn, _ = check.check(folder)
    except SystemExit as e:
        return [str(e)]
    text = (folder / "script.txt").read_text(encoding="utf-8")
    plan = tomllib.loads((folder / "images.toml").read_text(encoding="utf-8"))
    out = err + warn + [p for n, pic in plan.items() for p in make_image.problems(n, pic, text)]
    out += [f"no picture planned for {i}" for i in re.findall(r"\[img: (\w+)\.jpg\]", text) if i not in plan]
    if (n := len({ln.who for c in check.st.load(folder).chats for ln in c.lines})) > 4:
        out.append(f"{n} voices; 4 at most, one Gemini request each")
    return out


def add(root: Path, file: Path) -> dict[str, list[str]]:
    have, done, bad = {d.name[4:]: d for d in (root / "stories").iterdir()}, posted(root), {}
    for name, (script, pics) in read(file.read_text(encoding="utf-8")).items():
        folder = have.get(name)
        if folder and folder.name in done:
            sys.exit(f"{folder.name} is posted already: give the new story another name")
        if not folder:
            n = max([int(d.name[:3]) for d in (root / "stories").iterdir()] or [0]) + 1
            folder = root / "stories" / f"{n:03d}-{name}"
            folder.mkdir(parents=True)
        (folder / "script.txt").write_text(script, encoding="utf-8", newline="\n")
        (folder / "images.toml").write_text(pics, encoding="utf-8", newline="\n")
        bad[folder.name] = faults(folder)
    return bad


def order(root: Path, names: list[str]) -> list[str]:
    """Posted stories keep their folders (the log names them); the others get the next numbers in the wanted order."""
    done = posted(root)
    free = {d.name[4:]: d for d in sorted((root / "stories").iterdir()) if d.name not in done}
    if wrong := [n for n in names if n not in free] + [n for n in set(names) if names.count(n) > 1]:
        sys.exit(f"not in stories/, posted already, or named twice: {wrong}")
    first = max([int(n[:3]) for n in done] or [0]) + 1
    new = {n: f"{i:03d}-{n}" for i, n in enumerate(names + [n for n in free if n not in names], first)}
    works = {n: root / "work" / d.name for n, d in free.items()}
    for n, d in free.items():
        d.rename(d.with_name(f"moving-{n}"))
        if works[n].is_dir():
            works[n].rename(works[n].with_name(f"moving-{n}"))
    for n, to in new.items():
        for base in ("stories", "work"):
            if (d := root / base / f"moving-{n}").is_dir():
                d.rename(root / base / to)
    return list(new.values())


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    if len(sys.argv) < 2 or sys.argv[1] in ("-h", "--help"):
        sys.exit(__doc__)
    if sys.argv[1] == "--order":
        print("\n".join(order(ROOT, Path(sys.argv[2]).read_text(encoding="utf-8").split())))
        return
    bad = add(ROOT, Path(sys.argv[1]))
    for name, why in bad.items():
        print(name, "ok" if not why else "", *(f"\n  - {w}" for w in why))
    sys.exit(any(bad.values()))


if __name__ == "__main__":
    main()
