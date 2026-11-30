#!/usr/bin/env python3
"""Merge this run's post results into the latest queue.json from GitHub.

  python3 poster/merge_queue.py <ours.json> <latest queue.json (rewritten in place)>

For each post, a finished status from this run (posted / error / skipped / missed)
wins over 'queued' in the latest file. Everything else in the latest file
(approvals and edits made meanwhile) is kept. This stops two runs that finish
close together from overwriting each other's results.
"""
import json
import sys

FIELDS = ("status", "post_id", "reply_id", "permalink", "posted_at", "error")
ours = {p["id"]: p for p in json.load(open(sys.argv[1], encoding="utf-8"))["posts"]}
latest = json.load(open(sys.argv[2], encoding="utf-8"))
changed = 0
for p in latest["posts"]:
    o = ours.get(p["id"])
    if o and o.get("status") != "queued" and p.get("status") == "queued":
        for f in FIELDS:
            if f in o:
                p[f] = o[f]
        changed += 1
with open(sys.argv[2], "w", encoding="utf-8") as f:
    json.dump(latest, f, ensure_ascii=False, indent=2)
    f.write("\n")
print(f"merged {changed} result(s)")
