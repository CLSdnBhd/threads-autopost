#!/bin/bash
# Sync IG lead reminders: Matcher clients dump -> encrypted kick/ig_leads.json on branch claude/leads.
# Usage: poster/lead_sync.sh <clients-dump.json>   (db_list output, JSON array, or JSON lines)
# Never switches the branch of this checkout: it uses a throwaway worktree.
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
IN=$(cd "$(dirname "$1")" && pwd)/$(basename "$1")
cd "$ROOT"
git fetch -q origin main
git fetch -q origin claude/leads 2>/dev/null || true
TMP=$(mktemp -d)
trap 'git -C "$ROOT" worktree remove --force "$TMP/wt" 2>/dev/null || true; rm -rf "$TMP"' EXIT
git show origin/claude/leads:kick/ig_leads.json > "$TMP/prev.json" 2>/dev/null || : > "$TMP/prev.json"
git worktree add -q --detach "$TMP/wt" origin/main
python3 poster/lead_reminders.py pack "$IN" --prev "$TMP/prev.json" --out "$TMP/wt/kick/ig_leads.json" | tee "$TMP/out.txt"
if tail -1 "$TMP/out.txt" | grep -q '^CHANGED'; then
  cd "$TMP/wt"
  git add -f kick/ig_leads.json
  git -c user.name=threads-autopost -c user.email=actions@users.noreply.github.com commit -q -m "IG lead reminders: sync (encrypted) [skip campaign]"
  git push -q -f origin HEAD:refs/heads/claude/leads
  echo "PUSHED"
else
  echo "NOTHING TO PUSH"
fi
