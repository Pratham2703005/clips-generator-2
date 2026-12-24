"""The morning mail: did today's Short go out, and how the earlier ones do on Instagram and YouTube.

  python tools/daily/report.py [--dry-run]      --dry-run writes work/report.html and sends nothing

The workflow says how each step ended (OUT_MAKE, OUT_INSTAGRAM, OUT_YOUTUBE) and which story it was (STORY); why a step failed
is read from work/log/<step>.txt. The numbers of every report are kept in content/stats.json, so each one stands next to
yesterday's. Read on a phone: one column, no icons, green = up, red = down. Sent with Gmail (SMTP_USER, SMTP_PASSWORD) to
REPORT_TO. A platform that doesn't answer never stops the mail.
"""
from __future__ import annotations

import html
import os
import smtplib
import sys
from datetime import date, datetime, timedelta, timezone
from email.message import EmailMessage
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as c  # noqa: E402
import story_queue  # noqa: E402

GREEN, RED, GREY, INK = "#15803d", "#b91c1c", "#6b7280", "#111827"
IG_COLOR, YT_COLOR = "#c026d3", "#dc2626"
IG_METRICS = ["views", "reach", "likes", "comments", "shares", "saved", "ig_reels_avg_watch_time", "reels_skip_rate"]


# ---- the numbers

def instagram_now(posts: list[dict]) -> dict:
    import instagram as ig
    user = c.env("IG_USER_ID")
    acct = ig.graph(user, {"fields": "followers_count,media_count"})
    out = {"followers": acct.get("followers_count"), "reels": {}}
    for mid in [p["instagram_id"] for p in posts if p.get("instagram_id")]:
        nums: dict = {}

        def take(metrics: list[str]) -> None:
            for d in ig.graph(f"{mid}/insights", {"metric": ",".join(metrics)}).get("data", []):
                nums[d["name"]] = (d.get("values") or [{}])[0].get("value")
        try:
            take(IG_METRICS)
        except c.ApiError:                                  # one metric this account can't have refuses the whole call
            for m in IG_METRICS:
                try:
                    take([m])
                except c.ApiError:
                    pass
        out["reels"][mid] = {"views": nums.get("views"), "likes": nums.get("likes"), "comments": nums.get("comments"),
                             "shares": nums.get("shares"), "saves": nums.get("saved"), "skip": nums.get("reels_skip_rate"),
                             "watch": round(nums["ig_reels_avg_watch_time"] / 1000, 1) if nums.get("ig_reels_avg_watch_time") else None}
    return out


def youtube_now(posts: list[dict]) -> dict:
    import youtube as yt
    tok = yt.token()
    ch = yt.channel(tok)
    out = {"followers": int(ch["statistics"].get("subscriberCount", 0)), "reels": {}}
    ids = [p["youtube_id"] for p in posts if p.get("youtube_id")]
    for i in range(0, len(ids), 50):
        for v in yt.get("videos", tok, part="statistics", id=",".join(ids[i:i + 50])).get("items", []):
            s = v["statistics"]
            out["reels"][v["id"]] = {"views": int(s.get("viewCount", 0)), "likes": int(s.get("likeCount", 0)), "comments": int(s.get("commentCount", 0))}
    try:                                                    # watch time comes a day or two late, and needs its own permission
        q = {"ids": "channel==MINE", "startDate": posts[0]["day"], "endDate": c.today(), "dimensions": "video", "sort": "-views",
             "metrics": "views,averageViewDuration,averageViewPercentage,shares", "maxResults": 200}
        d = c.call("https://youtubeanalytics.googleapis.com/v2/reports?" + c.urllib.parse.urlencode(q), headers={"Authorization": f"Bearer {tok}"})
        for vid, _, secs, share, shares in d.get("rows", []):
            if vid in out["reels"]:
                out["reels"][vid].update(watch=round(secs, 1), watched=round(share), shares=shares)
    except (c.ApiError, IndexError):
        pass
    return out


def totals(snap: dict | None, platform: str) -> dict:
    p = (snap or {}).get(platform) or {}
    views = [r.get("views") for r in p.get("reels", {}).values() if r.get("views") is not None]
    return {"followers": p.get("followers"), "views": sum(views) if views else None}


def before(stats: list[dict], at: datetime, hours: float) -> dict | None:
    """The report nearest to `hours` ago, within half a day of it."""
    want = at - timedelta(hours=hours)
    near = min(((abs((datetime.fromisoformat(s["at"]) - want).total_seconds()), i) for i, s in enumerate(stats)), default=None)
    return stats[near[1]] if near and near[0] <= 12 * 3600 else None


# ---- the page

def esc(x) -> str:
    return html.escape(str(x))


def n(v) -> str:
    return "-" if v is None else f"{v:,}" if isinstance(v, int) else f"{v:,.1f}"


def change(new, old, less_is_better: bool = False) -> str:
    """"+12%" in green or "-4%" in red; nothing when there is nothing to compare."""
    if new is None or old is None:
        return ""
    if not old:
        return f'<span style="color:{GREEN}">new</span>' if new else ""
    p = round(100 * (new - old) / old)
    if not p:
        return f'<span style="color:{GREY}">0%</span>'
    color = GREEN if (p > 0) != less_is_better else RED
    return f'<span style="color:{color}">{p:+d}%</span>'


def card(title: str, body: str) -> str:
    return (f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin:0 0 12px;background:#fff;border-radius:12px">'
            f'<tr><td style="padding:14px 16px"><div style="font-size:13px;font-weight:700;color:{GREY};margin-bottom:8px">{esc(title)}</div>{body}</td></tr></table>')


def table(rows: list[list[str]], head: list[str] | None = None) -> str:
    out = '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="font-size:15px">'
    if head:
        out += "<tr>" + "".join(f'<td style="padding:2px 0 4px;font-size:12px;color:{GREY};text-align:{"left" if i == 0 else "right"}">{esc(h)}</td>'
                                for i, h in enumerate(head)) + "</tr>"
    for r in rows:
        out += "<tr>" + "".join(f'<td style="padding:5px 0;border-top:1px solid #f1f1f4;text-align:{"left" if i == 0 else "right"};vertical-align:top">{x}</td>'
                                for i, x in enumerate(r)) + "</tr>"
    return out + "</table>"


NAMES = {"instagram": "Instagram", "youtube": "YouTube"}
COLORS = {"instagram": IG_COLOR, "youtube": YT_COLOR}


def bars(rows: list[tuple[str, dict[str, int]]]) -> str:
    """One reel per row, a bar for each platform's views."""
    most = max([v for _, x in rows for v in x.values()] + [1])

    def bar(v: int, color: str) -> str:
        w = max(1, round(70 * v / most))
        return (f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr><td width="{w}%" style="background:{color};height:10px;border-radius:3px;font-size:1px">&nbsp;</td>'
                f'<td style="font-size:12px;color:{INK};padding-left:6px;line-height:14px">{n(v)}</td></tr></table>')
    out = '<div style="font-size:12px;margin-bottom:6px">' + " &nbsp; ".join(f'<b style="color:{COLORS[p]}">{NAMES[p]}</b>' for p in rows[0][1]) + "</div>"
    for label, x in rows:
        out += f'<div style="font-size:13px;margin:8px 0 2px">{esc(label)}</div>' + '<div style="height:2px"></div>'.join(bar(v, COLORS[p]) for p, v in x.items())
    return out


def title_of(story: str) -> str:
    try:
        return c.nice(c.st.load(c.ROOT / "stories" / story).title).rstrip(" 💀🔥😭😱")
    except (SystemExit, OSError):
        return story


def why(step: str) -> str:
    """The last lines a failed step printed."""
    f = c.ROOT / "work" / "log" / f"{step}.txt"
    lines = [x.strip() for x in f.read_text(encoding="utf-8", errors="replace").splitlines() if x.strip()] if f.is_file() else []
    keep = [x for x in lines if not x.startswith(("File ", "Traceback", ">", "^"))][-2:]
    return c.scrub(" ".join(keep))[-400:] or "no output"


def build(posts: list[dict], stats: list[dict], new: dict, story: str, outcome: dict, errors: dict, left: list[tuple[str, str]], at: datetime) -> tuple[str, str]:
    """(subject, page)."""
    today, old, older = c.today(), before(stats, at, 24), before(stats, at, 48)
    row = next((p for p in posts if p["day"] == today), {})
    failed = [s for s in ("make", "instagram", "youtube") if outcome.get(s) in ("failure", "cancelled")]
    cards, names = [], {p: NAMES[p] for p in NAMES if p in c.platforms()}

    def state(step: str, key: str) -> str:
        if row.get(f"{key}_url") or row.get(f"{key}_id"):
            return f'<a href="{esc(row.get(f"{key}_url", ""))}" style="color:{GREEN};font-weight:700;text-decoration:none">Posted</a>'
        return f'<b style="color:{RED}">{"Failed" if step in failed or "make" in failed else "Not posted"}</b>'
    if story:
        rows = [[NAMES[p], state(p, p)] for p in names]
        if row.get("instagram_story_error"):
            rows.append(["Instagram story", f'<b style="color:{RED}">Failed</b>'])
        cards.append(card("Today", f'<div style="font-size:18px;font-weight:700;margin-bottom:8px">{esc(title_of(story))}</div>' + table(rows)))
    for step in failed:
        cards.append(card({"make": "The video was not made", "instagram": "Instagram failed", "youtube": "YouTube failed"}[step],
                          f'<div style="font-size:13px;color:{RED};word-break:break-word">{esc(why(step))}</div>'))
    if row.get("instagram_story_error"):
        cards.append(card("Instagram story failed", f'<div style="font-size:13px;color:{RED};word-break:break-word">{esc(row["instagram_story_error"])}</div>'))
    for name, e in errors.items():
        cards.append(card(f"{name} gave no numbers", f'<div style="font-size:13px;color:{RED};word-break:break-word">{esc(e)}</div>'))

    rows = []
    for p, name in names.items():
        if not new.get(p):
            continue
        t, o, oo = totals(new, p), totals(old, p), totals(older, p)
        rows.append([f"{name} followers", f"<b>{n(t['followers'])}</b>", change(t["followers"], o["followers"])])
        gain = t["views"] - o["views"] if None not in (t["views"], o["views"]) else t["views"]
        last = o["views"] - oo["views"] if None not in (o["views"], oo["views"]) else None
        rows.append([f"{name} views, last 24 h", f"<b>{n(gain)}</b>", change(gain, last)])
    if rows:
        cards.append(card("Growth", table(rows, ["", "Now", "vs yesterday"])))

    past = [p for p in posts if p["day"] < today]
    get = lambda snap, p, plat: ((snap or {}).get(plat) or {}).get("reels", {}).get(p.get(f"{plat}_id", ""), {})  # noqa: E731
    if past:
        y, prev = past[-1], past[-2] if len(past) > 1 else {}
        lines = []
        for key, label, less in (("views", "Views", False), ("likes", "Likes", False), ("comments", "Comments", False), ("shares", "Shares", False),
                                 ("saves", "Saves", False), ("watch", "Seconds watched", False), ("watched", "Watched, %", False), ("skip", "Skipped, %", True)):
            cells, any_ = [label], False
            for plat in names:
                a, b = get(new, y, plat).get(key), get(old, prev, plat).get(key)      # yesterday's reel against the one before at the same age
                any_ |= a is not None
                cells.append(f"<b>{n(a)}</b> {change(a, b, less)}" if a is not None else "")
            if any_:
                lines.append(cells)
        if lines:
            cards.append(card("Yesterday's reel, vs the one before", f'<div style="font-size:15px;font-weight:700;margin-bottom:6px">{esc(title_of(y["story"]))}</div>'
                              + table(lines, ["", *names.values()])))
        k = c.config()["report"]["reels"]
        chart = [(f"{date.fromisoformat(p['day']):%d %b}  {title_of(p['story'])}", {x: get(new, p, x).get("views") or 0 for x in names})
                 for p in past[-k:]]
        if any(v for _, x in chart for v in x.values()):
            cards.append(card(f"Views of the last {len(chart)} reels" if len(chart) > 1 else "Views", bars(chart[::-1])))
        best = sorted(past, key=lambda p: -sum(get(new, p, x).get("views") or 0 for x in names))[:3]
        rows = [[esc(title_of(p["story"])), f"<b>{n(sum(get(new, p, x).get('views') or 0 for x in names))}</b>"] for p in best
                if sum(get(new, p, x).get("views") or 0 for x in names)]
        if len(past) > 3 and rows:
            cards.append(card("Best so far", table(rows, ["", "Views"])))
    if left:
        cards.append(card("Stories ready", table([["Left", f"<b>{len(left)}</b>"], ["Last one on", f"<b>{date.fromisoformat(left[-1][0]):%d %b}</b>"]])))
    subject = f"{'FAILED: ' if failed else ''}{title_of(story) if story else 'No story left'} ({date.fromisoformat(today):%d %b})"
    page = ('<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"></head>'
            f'<body style="margin:0;padding:12px;background:#f3f4f6;font-family:-apple-system,Segoe UI,Roboto,Arial,sans-serif;color:{INK}">'
            f'<div style="max-width:480px;margin:0 auto">{"".join(cards)}</div></body></html>')
    return subject, page


def main() -> None:
    dry, at = "--dry-run" in sys.argv, datetime.now(timezone.utc)
    posts, stats, new, errors = c.read("posts"), c.read("stats"), {"at": at.isoformat(timespec="seconds")}, {}
    for name, need, fetch in (("instagram", "IG_ACCESS_TOKEN", instagram_now), ("youtube", "YT_REFRESH_TOKEN", youtube_now)):
        if name not in c.platforms():
            continue
        try:
            if not c.env(need):
                raise c.ApiError(f"{need} is not set")
            new[name] = fetch(posts)
        except Exception as e:  # noqa: BLE001 - the mail goes out whatever one platform answers
            errors[NAMES[name]] = c.scrub(str(e))[:300]
    outcome = {s: os.environ.get(f"OUT_{s.upper()}", "") for s in ("make", "instagram", "youtube")}
    story = os.environ.get("STORY", "") or c.posted(c.today()).get("story", "")
    left = [x for x in story_queue.plan(c.today(), story_queue.stories(c.ROOT), posts) if x[0] > c.today()]
    subject, page = build(posts, stats, new, story, outcome, errors, left, at)
    out = c.ROOT / "work" / "report.html"
    out.parent.mkdir(exist_ok=True)
    out.write_text(page, encoding="utf-8")
    if dry:
        print(f"{subject}\n{out}")
        return
    if new.get("instagram") or new.get("youtube"):
        c.write("stats", (stats + [new])[-400:])
    user, password = c.env("SMTP_USER"), c.env("SMTP_PASSWORD")
    if not user or not password:
        sys.exit("SMTP_USER and SMTP_PASSWORD are not set: no mail")
    m = EmailMessage()
    m["Subject"], m["From"], m["To"] = subject, f"Text stories <{user}>", c.env("REPORT_TO") or user
    m.set_content("This report is an HTML page.")
    m.add_alternative(page, subtype="html")
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=60) as s:
        s.login(user, password.replace(" ", ""))
        s.send_message(m)
    print("mail sent")


if __name__ == "__main__":
    main()
