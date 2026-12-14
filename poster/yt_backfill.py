#!/usr/bin/env python3
"""Upload reels that are already on Facebook/Instagram/TikTok to YouTube Shorts too.

YouTube's free API quota allows about 6 uploads a day (resets 4 PM Malaysia
time), so this uploads a few per run, oldest first, and leaves room for the
8 PM reel. Runs daily from .github/workflows/yt-backfill.yml.

  python3 poster/yt_backfill.py --max 4        upload up to 4
  python3 poster/yt_backfill.py --dry-run      list what's left

Reels with "yt_skip": true (e.g. third-party clips) are never uploaded.
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import reels  # noqa: E402
from ig_ready import ready  # noqa: E402


def todo(q):
    out = []
    for p in sorted(q["posts"], key=lambda x: x["slot"]):
        res = p.get("results", {})
        on_meta = any(res.get(k, {}).get("status") == "posted" for k in ("facebook", "instagram", "tiktok"))
        if (p.get("approved") and on_meta and not p.get("yt_skip")
                and res.get("youtube", {}).get("status") != "posted"
                and p.get("status") in ("posted", "partial")
                and os.path.exists(os.path.join(reels.ROOT, p["video"]))):
            out.append(p)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--max", type=int, default=4)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    q = reels.load_queue()
    left = todo(q)
    print(f"{len(left)} reels posted elsewhere, not yet on YouTube")
    if a.dry_run:
        for p in left:
            print(f"  {p['slot']}  {p['id']}  {reels.yt_title(p)}")
        return
    done, failed = [], []
    for p in left[:a.max]:
        try:
            video, _ = ready(os.path.join(reels.ROOT, p["video"]))
            vid, link = reels.post_youtube(p, video)
            p.setdefault("results", {})["youtube"] = {
                "status": "posted", "id": vid, "permalink": link,
                "posted_at": reels.now_myt().strftime("%Y-%m-%d %H:%M"), "note": "backfill"}
            if "youtube" not in p.get("platforms", []):
                p["platforms"] = p.get("platforms", list(reels.PLATFORMS)) + ["youtube"]
            done.append((p, link))
            print(f"  ✓ {p['id']}: {link}")
        except Exception as e:
            failed.append(p)
            print(f"  ✗ {p['id']}: {e}")
            reels.save_queue(q)
            if "quota" in str(e).lower():
                break
        reels.save_queue(q)
    remaining = len(left) - len(done)
    if done or failed:
        msg = f"▶️ YouTube catch-up: {len(done)} older reel(s) uploaded"
        msg += "".join(f"\n- {p['title'].split('(')[0].strip()}: {link}" for p, link in done)
        if failed:
            msg += f"\n⚠️ {len(failed)} failed (will retry next run)"
        msg += f"\n{remaining} left." if remaining else "\nAll older reels are now on YouTube ✅"
        reels.tg(msg)
    if failed and not done:
        sys.exit(1)


if __name__ == "__main__":
    main()
