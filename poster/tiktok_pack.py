#!/usr/bin/env python3
"""Daily TikTok pack: sends Calvin today's reel (video + ready-to-paste caption) on Telegram.

Calvin uploads to TikTok himself. Run by .github/workflows/tiktok-pack.yml late each morning (MYT);
queue/tiktok_sent.json remembers the last day sent so the back-up runs don't send twice.

  python3 poster/tiktok_pack.py            send today's pack (once per day)
  python3 poster/tiktok_pack.py --dry-run  show what it would send
  python3 poster/tiktok_pack.py --force    send even if today's pack already went out

A reel with "tiktok": "scheduled" is already on TikTok: the message says not to post it twice.
Env: TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID.
"""
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import reels  # noqa: E402

STATE = os.path.join(reels.ROOT, "queue", "tiktok_sent.json")
MAX_BYTES = 49_000_000          # Telegram bots can send files up to 50 MB
LIVE = ("queued", "partial", "posted")


def tg_call(method, fields, video=None):
    """One Telegram call; retries network trouble and rate limits. Never prints the token."""
    b = uuid.uuid4().hex
    body = b"".join(f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode() for k, v in fields.items())
    if video:
        with open(video, "rb") as f:
            body += (f'--{b}\r\nContent-Disposition: form-data; name="video"; filename="{os.path.basename(video)}"\r\n'
                     "Content-Type: video/mp4\r\n\r\n").encode() + f.read() + b"\r\n"
    body += f"--{b}--\r\n".encode()
    url = f"https://api.telegram.org/bot{os.environ['TELEGRAM_BOT_TOKEN'].strip()}/{method}"
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, data=body, headers={"Content-Type": f"multipart/form-data; boundary={b}"})
            with urllib.request.urlopen(req, timeout=300) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            err = f"HTTP {e.code}: {e.read().decode(errors='replace')[:300]}"
            if e.code != 429 and e.code < 500:
                break
        except OSError as e:
            err = type(e).__name__
        time.sleep(5 * (attempt + 1))
    raise SystemExit(f"Telegram {method} failed: {err}")


def fit(path):
    """Shrink a video that is too big for Telegram."""
    if os.path.getsize(path) <= MAX_BYTES:
        return path
    secs = float(subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path]))
    out = os.path.join(tempfile.mkdtemp(), os.path.basename(path))
    kbps = int(MAX_BYTES * .92 * 8 / secs / 1000) - 192
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", path, "-c:v", "libx264", "-preset", "medium", "-b:v", f"{kbps}k", "-maxrate", f"{kbps}k",
                    "-bufsize", f"{kbps * 2}k", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", out], check=True)
    return out


def main():
    dry, force = "--dry-run" in sys.argv, "--force" in sys.argv
    now = reels.now_myt()
    today = f"{now:%Y-%m-%d}"
    state = json.load(open(STATE)) if os.path.exists(STATE) else {}
    if state.get("last_day") == today and not (dry or force):
        print(f"Already sent for {today}")
        return
    posts = [p for p in sorted(reels.load_queue()["posts"], key=lambda p: p["slot"]) if p.get("approved") and p.get("status") in LIVE]
    due = [p for p in posts if p["slot"].startswith(today)]
    todo = []
    for p in due:
        when = f"{reels.parse_slot(p['slot']):%-I:%M %p}"
        if p.get("tiktok") == "scheduled":
            head = f"🎵 TikTok today: {p['title']}\n\n⚠️ This one should already be scheduled on TikTok for {when}. Check TikTok Studio, and only post it if it's missing."
        else:
            head = f"🎵 TikTok today, post at {when}: {p['title']}\n\nCaption is in the next message, just copy and paste."
        todo.append((p, head))
    if not due:
        nxt = next((p for p in posts if p["slot"][:10] > today), None)
        msg = "🎵 No new reel for TikTok today." + (f"\nNext: {reels.parse_slot(nxt['slot']):%a %-d %b, %-I:%M %p}, {nxt['title']}" if nxt else "\nNothing is queued after today.")
        print(msg)
        if not dry:
            tg_call("sendMessage", {"chat_id": os.environ["TELEGRAM_CHAT_ID"], "text": msg})
    for p, head in todo:
        print(f"{head}\n--- caption ---\n{reels.full_caption(p)}\n")
        if not dry:
            chat = os.environ["TELEGRAM_CHAT_ID"]
            tg_call("sendVideo", {"chat_id": chat, "caption": head[:1024], "width": 1080, "height": 1920, "supports_streaming": "true"}, fit(os.path.join(reels.ROOT, p["video"])))
            tg_call("sendMessage", {"chat_id": chat, "text": reels.full_caption(p)})
    if not dry:
        json.dump({"last_day": today, "sent": [p["id"] for p in due]}, open(STATE, "w"), indent=2)


if __name__ == "__main__":
    main()
