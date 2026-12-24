"""Saves IG_ACCESS_TOKEN and IG_USER_ID of the account the Shorts go to, after checking the token.

  python tools/daily/authorize_instagram.py              asks for the token (hidden), saves into .env here
  python tools/daily/authorize_instagram.py --github     the same, straight into the repo's GitHub secrets

The token comes from the Meta app: Use cases -> Manage messaging & content on Instagram -> Customize -> API setup with Unified
login -> Generate access tokens. The account's ID is looked up with it. Nothing secret is printed.
"""
from __future__ import annotations

import getpass
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as c  # noqa: E402

GRAPH = f"https://graph.facebook.com/{c.config()['instagram']['api_version']}"
NEEDED = ("instagram_basic", "instagram_content_publish", "instagram_manage_insights")


def ask(path: str, token: str, **fields) -> list[dict]:
    try:
        return c.call(f"{GRAPH}/{path}?" + c.urllib.parse.urlencode({**fields, "access_token": token})).get("data", [])
    except c.ApiError as e:
        sys.exit(str(e).replace(token, "***"))


def missing(permissions: list[dict]) -> list[str]:
    ok = {p["permission"] for p in permissions if p.get("status") == "granted"}
    return [n for n in NEEDED if n not in ok]


def save(values: dict[str, str], github: bool) -> None:
    if github:
        for k, v in values.items():
            r = subprocess.run(["gh", "secret", "set", k], input=v, text=True, capture_output=True, cwd=c.ROOT)
            print(f"{k}: {'saved' if r.returncode == 0 else 'NOT saved: ' + r.stderr.strip()}")
        return
    f = c.ROOT / ".env"
    keep = [ln for ln in (f.read_text(encoding="utf-8").splitlines() if f.is_file() else []) if ln.split("=", 1)[0].strip() not in values]
    f.write_text("\n".join(keep + [f"{k}={v}" for k, v in values.items()]) + "\n", encoding="utf-8")
    print("saved in .env (not in git)")


def main() -> None:
    token = getpass.getpass("Paste the Instagram token (it stays hidden), then Enter: ").strip()
    if not token.startswith("EA"):
        sys.exit("this is not a token of the 'API setup with Unified login' tab (those start with EA)")
    if lacks := missing(ask("me/permissions", token)):
        sys.exit("the token may not do everything: add " + ", ".join(lacks) + " under 'Edit permissions' in the configuration, then make a new token")
    for a in ask("me/assigned_instagram_accounts", token, fields="id,username"):
        if input(f"Is @{a['username']} the account for the text stories? [y/n] ").strip().lower() == "y":
            return save({"IG_USER_ID": a["id"], "IG_ACCESS_TOKEN": token}, "--github" in sys.argv)
    sys.exit("nothing saved: the token belongs to no other account. Press 'Generate token' in the row of the right account.")


if __name__ == "__main__":
    main()
