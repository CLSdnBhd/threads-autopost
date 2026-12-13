#!/usr/bin/env python3
"""One-time YouTube sign-in for the reels poster. Run on the Mac:

  python3 poster/youtube_auth.py path/to/client_secret.json

It opens Google's sign-in page. Pick the account that owns the YouTube channel
and allow "Manage your YouTube videos". The script then prints YT_CLIENT_ID,
YT_CLIENT_SECRET and YT_REFRESH_TOKEN and appends them to .env (never committed).
Copy the same three values into the repo's GitHub secrets.
Standard library only.
"""
import http.server
import json
import os
import secrets
import sys
import urllib.parse
import urllib.request
import webbrowser

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCOPE = "https://www.googleapis.com/auth/youtube.upload https://www.googleapis.com/auth/youtube.readonly"
PORT = 8765


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    c = json.load(open(sys.argv[1]))
    c = c.get("installed") or c.get("web") or c
    cid, sec = c["client_id"], c["client_secret"]
    redirect = f"http://127.0.0.1:{PORT}/"
    state = secrets.token_urlsafe(16)
    url = "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode({
        "client_id": cid, "redirect_uri": redirect, "response_type": "code", "scope": SCOPE,
        "access_type": "offline", "prompt": "consent", "state": state})
    got = {}

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            if q.get("state", [""])[0] == state:
                got.update({k: v[0] for k, v in q.items()})
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write("<h2>Done. You can close this tab.</h2>".encode())

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", PORT), H)
    print("Opening Google sign-in... if it doesn't open, paste this link in the browser:\n" + url)
    webbrowser.open(url)
    while "code" not in got and "error" not in got:
        srv.handle_request()
    if "error" in got:
        sys.exit("Google said: " + got["error"])
    data = urllib.parse.urlencode({"code": got["code"], "client_id": cid, "client_secret": sec,
                                   "redirect_uri": redirect, "grant_type": "authorization_code"}).encode()
    with urllib.request.urlopen("https://oauth2.googleapis.com/token", data, timeout=60) as r:
        tok = json.loads(r.read())
    rt = tok.get("refresh_token")
    if not rt:
        sys.exit("No refresh token came back. Remove the app at myaccount.google.com/permissions and run again.")
    with open(os.path.join(ROOT, ".env"), "a") as f:
        f.write(f"\nYT_CLIENT_ID={cid}\nYT_CLIENT_SECRET={sec}\nYT_REFRESH_TOKEN={rt}\n")
    print("Saved YT_CLIENT_ID, YT_CLIENT_SECRET and YT_REFRESH_TOKEN to .env")


if __name__ == "__main__":
    main()
