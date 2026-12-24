"""One-time sign-in for the channel the Shorts go to. Saves YT_CLIENT_ID, YT_CLIENT_SECRET and YT_REFRESH_TOKEN.

  python tools/daily/authorize_youtube.py --client-json C:/Users/<you>/Downloads/client_secret_....json      into .env here
  python tools/daily/authorize_youtube.py --github                 the same, typed in, straight into the repo's GitHub secrets
  python tools/daily/authorize_youtube.py --github --client-env ../video-generator/.env      with the client from that .env

The client is a "Desktop app" OAuth client from Google Cloud (Google Auth Platform -> Clients). The one video-generator uses
works here too: the channel is what you pick at sign-in, not the client. Nothing secret is printed.
"""
from __future__ import annotations

import argparse
import base64
import getpass
import hashlib
import http.server
import json
import secrets
import subprocess
import sys
import threading
import urllib.parse
import webbrowser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as c  # noqa: E402

SCOPES = ["https://www.googleapis.com/auth/youtube.upload", "https://www.googleapis.com/auth/youtube.readonly",
          "https://www.googleapis.com/auth/yt-analytics.readonly"]


def sign_in(client: dict) -> dict:
    """Google's loopback flow with PKCE: the tokens."""
    got: dict = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            got.update({k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).items()})
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"<h3>Done. You can close this tab.</h3>" if "code" in got else b"<h3>That did not work, see the terminal.</h3>")

        def log_message(self, *args):            # keeps the code out of the terminal
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    back, verifier, state = f"http://127.0.0.1:{server.server_port}", secrets.token_urlsafe(64), secrets.token_urlsafe(16)
    url = "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode({
        "client_id": client["client_id"], "redirect_uri": back, "response_type": "code", "scope": " ".join(SCOPES), "state": state,
        "access_type": "offline", "prompt": "consent", "code_challenge_method": "S256",
        "code_challenge": base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()})
    t = threading.Thread(target=server.handle_request, daemon=True)
    t.start()
    print("Sign in and pick the channel for these Shorts. If no browser opens, open this link:\n" + url, flush=True)
    webbrowser.open(url)
    t.join(timeout=600)
    server.server_close()
    if got.get("state") != state or "code" not in got:
        sys.exit(f"the sign-in did not finish: {got.get('error', 'no answer within 10 minutes')}")
    return c.call("https://oauth2.googleapis.com/token", {"code": got["code"], "client_id": client["client_id"], "code_verifier": verifier,
                                                         "client_secret": client["client_secret"], "redirect_uri": back, "grant_type": "authorization_code"})


def client_from_env(file: Path) -> dict:
    """Only the client: the refresh token in another project's .env belongs to that project's channel."""
    rows = dict(ln.split("=", 1) for ln in file.read_text(encoding="utf-8").splitlines() if "=" in ln and not ln.lstrip().startswith("#"))
    rows = {k.strip(): v.strip().strip("'\"") for k, v in rows.items()}
    return {"client_id": rows.get("YT_CLIENT_ID", ""), "client_secret": rows.get("YT_CLIENT_SECRET", "")}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--client-json", type=Path)
    p.add_argument("--client-env", type=Path, help="a .env with YT_CLIENT_ID and YT_CLIENT_SECRET; its other lines are not used")
    p.add_argument("--github", action="store_true", help="save as GitHub secrets of this repo (gh must be signed in), not into .env")
    a = p.parse_args()
    if a.client_json:
        raw = json.loads(a.client_json.read_text(encoding="utf-8"))
        client = raw.get("installed") or raw.get("web") or {}
    elif a.client_env:
        client = client_from_env(a.client_env)
    else:
        client = {"client_id": input("Client ID: ").strip(), "client_secret": getpass.getpass("Client secret (hidden): ").strip()}
    if not client.get("client_id") or not client.get("client_secret"):
        sys.exit("both the client ID and the secret are needed (a 'Desktop app' client from Google Cloud)")
    tok = sign_in(client)
    if "refresh_token" not in tok:
        sys.exit("Google gave no refresh token: remove the app at myaccount.google.com/permissions and run this again")
    for s, what in zip(SCOPES, ("uploading", "the channel's numbers", "watch time")):
        if s not in tok.get("scope", ""):
            sys.exit(f"{what} was not allowed: run this again and tick every box")
    ch = c.call("https://www.googleapis.com/youtube/v3/channels?part=snippet&mine=true", headers={"Authorization": f"Bearer {tok['access_token']}"})
    ch = (ch.get("items") or [{}])[0]
    print(f"signed in as: {ch.get('snippet', {}).get('title', '?')} ({ch.get('id', 'no channel')})")
    if input("Is this the channel for the text stories? [y/n] ").strip().lower() != "y":
        sys.exit("nothing saved. Run it again and pick the other channel.")
    values = {"YT_CLIENT_ID": client["client_id"], "YT_CLIENT_SECRET": client["client_secret"], "YT_REFRESH_TOKEN": tok["refresh_token"]}
    if a.github:
        for k, v in values.items():
            r = subprocess.run(["gh", "secret", "set", k], input=v, text=True, capture_output=True, cwd=c.ROOT)
            print(f"{k}: {'saved' if r.returncode == 0 else 'NOT saved: ' + r.stderr.strip()}")
    else:
        f = c.ROOT / ".env"
        keep = [ln for ln in (f.read_text(encoding="utf-8").splitlines() if f.is_file() else []) if ln.split("=", 1)[0].strip() not in values]
        f.write_text("\n".join(keep + [f"{k}={v}" for k, v in values.items()]) + "\n", encoding="utf-8")
        print("saved in .env (not in git)")
    print(f'now put channel_id = "{ch.get("id")}" into tools/daily/config.toml')


if __name__ == "__main__":
    main()
