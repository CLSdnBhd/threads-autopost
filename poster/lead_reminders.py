#!/usr/bin/env python3
"""Instagram DM "reply later" reminders on Calvin's Telegram.

Leads live in the PP Property Matcher artifact (clients collection, source
"Instagram DM"). A sync step (cloud routine or a Mac session) dumps that
collection and runs `pack`, which writes kick/ig_leads.json on branch
claude/leads. This repo is PUBLIC, so every lead's details are encrypted with
leads/leads_pub.pem; only the due time and a short id are in the clear. The
GitHub Action runs `send`, decrypts with the LEADS_PRIVATE_KEY secret, and sends
each due lead to Telegram: one message with the facts and links, one with the
draft reply alone (easy to long-press copy). Without the secret it still sends a
"lead due" ping with no details.

  python3 poster/lead_reminders.py pack clients.json [--prev old.json] [--out kick/ig_leads.json]
  python3 poster/lead_reminders.py send [--file kick/ig_leads.json] [--dry-run]
  python3 poster/lead_reminders.py show [--file ...]     decrypt and print (needs LEADS_PRIVATE_KEY)

Env (send): TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, LEADS_PRIVATE_KEY (PEM text)
"""
import base64
import datetime as dt
import hashlib
import json
import os
import secrets
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PUB = os.path.join(ROOT, "leads", "leads_pub.pem")
SENT = os.path.join(ROOT, "queue", "ig_leads_sent.json")
OUT = os.path.join(ROOT, "kick", "ig_leads.json")
MYT = dt.timezone(dt.timedelta(hours=8))
WA = "60175495418"
MATCHER = "https://claude.ai/artifact/QvQQ2ccj8BrRcb5B7y52K3"
RENAG_AFTER_H = 12   # still overdue after this long: remind again once a day, after 9am


def now_myt():
    return dt.datetime.now(MYT)


# ---------------- crypto (openssl, present on the Mac and on GitHub runners) ----------------
def _run(args, data, env=None):
    p = subprocess.run(args, input=data, capture_output=True, env={**os.environ, **(env or {})})
    if p.returncode:
        raise RuntimeError(p.stderr.decode(errors="replace").strip() or "openssl failed")
    return p.stdout


def encrypt(obj, pub=PUB):
    key = secrets.token_hex(32)
    ct = _run(["openssl", "enc", "-aes-256-cbc", "-pbkdf2", "-salt", "-pass", "env:LK"],
              json.dumps(obj, ensure_ascii=False).encode(), {"LK": key})
    ek = _run(["openssl", "pkeyutl", "-encrypt", "-pubin", "-inkey", pub,
               "-pkeyopt", "rsa_padding_mode:oaep", "-pkeyopt", "rsa_oaep_md:sha256"], key.encode())
    return base64.b64encode(ek).decode(), base64.b64encode(ct).decode()


def decrypt(k, c, pem):
    with tempfile.NamedTemporaryFile("w", suffix=".pem", delete=False) as f:
        f.write(pem if pem.endswith("\n") else pem + "\n")
        path = f.name
    try:
        os.chmod(path, 0o600)
        key = _run(["openssl", "pkeyutl", "-decrypt", "-inkey", path,
                    "-pkeyopt", "rsa_padding_mode:oaep", "-pkeyopt", "rsa_oaep_md:sha256"],
                   base64.b64decode(k)).decode()
    finally:
        os.unlink(path)
    out = _run(["openssl", "enc", "-d", "-aes-256-cbc", "-pbkdf2", "-pass", "env:LK"],
               base64.b64decode(c), {"LK": key})
    return json.loads(out)


# ---------------- pack (sync side) ----------------
def read_docs(path):
    """Accepts a JSON array, an object with 'documents'/'docs', or JSON lines (db_list style)."""
    raw = open(path, encoding="utf-8").read().strip()
    docs = []
    try:
        val = json.loads(raw)
        if isinstance(val, list):
            docs = val
        elif isinstance(val, dict) and ("data" in val or "id" in val):
            docs = [val]
        else:
            docs = val.get("documents") or val.get("docs") or []
    except json.JSONDecodeError:
        for line in raw.splitlines():
            line = line.strip()
            if line.startswith("{"):
                try:
                    docs.append(json.loads(line))
                except json.JSONDecodeError:
                    pass
    out = []
    for d in docs:
        if isinstance(d, dict) and isinstance(d.get("data"), dict):
            out.append({"id": d.get("id") or d.get("path", "").split("/")[-1], **d["data"]})
        elif isinstance(d, dict) and d.get("id"):
            out.append(d)
    return out


def is_ig(c):
    return bool(c.get("ig")) or c.get("source") == "Instagram DM"


def due_of(c):
    r = str(c.get("remindAt") or "").strip()
    if len(r) >= 16:
        return r[:16] + "+08:00"
    f = str(c.get("followUp") or "").strip()
    if len(f) == 10:
        return f + "T10:00+08:00"
    return None


def rmk(n):
    return f"RM{int(n) // 1000:,}K"


def fallback_draft(c):
    first = (str(c.get("name") or "").strip().lstrip("@").split() or ["there"])[0]
    area = c.get("areas") if c.get("areas") and c.get("areas") != "any" else "the area you like"
    return (f"Hi {first}, just following up on this. Still looking around {area}? I've got a few options "
            f"that could fit. WhatsApp me at wa.me/{WA} and I'll send them over 🙂")


def num(v):
    try:
        return float(v) if v is not None and str(v).strip() != "" else None
    except (ValueError, TypeError):
        return None


def lead_payload(c):
    return {
        "name": c.get("name") or "", "ig": str(c.get("ig") or "").lstrip("@"),
        "ask": c.get("ask") or "", "income": num(c.get("income")), "commitments": num(c.get("commitments")),
        "budget": num(c.get("budgetMax")), "areas": c.get("areas") or "", "stage": c.get("igStage") or "",
        "status": c.get("status") or "New lead", "nextStep": c.get("nextStep") or "",
        "draft": c.get("draft") or fallback_draft(c),
        "files": [f.get("label") or f.get("path") for f in c.get("files") or [] if isinstance(f, dict)],
        "phone": c.get("contact") or "",
    }


def pack(docs_path, prev_path=None, out=OUT, pub=PUB):
    leads, rows = [d for d in read_docs(docs_path) if is_ig(d)], []
    prev = {}
    if prev_path and os.path.exists(prev_path) and os.path.getsize(prev_path):
        try:
            prev = {x["id"]: x for x in json.load(open(prev_path, encoding="utf-8")).get("leads", [])}
        except Exception:
            prev = {}
    for c in leads:
        if c.get("status") in ("Closed", "On hold"):
            continue
        due = due_of(c)
        if not due:
            continue
        p = lead_payload(c)
        h = hashlib.sha256(json.dumps([due, p], sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]
        lid = hashlib.sha256(str(c["id"]).encode()).hexdigest()[:10]
        old = prev.get(lid)
        if old and old.get("h") == h and old.get("due") == due:
            rows.append(old)          # unchanged: keep the old ciphertext, so the file doesn't churn
            continue
        k, ct = encrypt(p, pub)
        rows.append({"id": lid, "due": due, "h": h, "k": k, "c": ct})
    rows.sort(key=lambda r: (r["due"], r["id"]))
    changed = [(r["id"], r["due"], r["h"]) for r in rows] != sorted(
        [(r["id"], r["due"], r["h"]) for r in prev.values()], key=lambda x: (x[1], x[0]))
    os.makedirs(os.path.dirname(out), exist_ok=True)
    body = {"v": 1, "updated": now_myt().strftime("%Y-%m-%d %H:%M") if changed else
            (json.load(open(prev_path)).get("updated") if prev_path and prev else ""), "leads": rows}
    with open(out, "w", encoding="utf-8") as f:
        json.dump(body, f, indent=1)
        f.write("\n")
    print(f"{len(leads)} Instagram lead(s) in the Matcher, {len(rows)} with a reminder")
    print("CHANGED" if changed else "UNCHANGED")
    return changed


# ---------------- send (GitHub Action side) ----------------
def tg(text):
    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not (token and chat):
        print("--- (no Telegram env, would send) ---\n" + text)
        return False
    try:
        data = urllib.parse.urlencode({"chat_id": chat, "text": text[:4000],
                                       "disable_web_page_preview": "true"}).encode()
        with urllib.request.urlopen(f"https://api.telegram.org/bot{token}/sendMessage", data, timeout=30) as r:
            return json.loads(r.read()).get("ok", False)
    except Exception as e:
        print(f"  (Telegram message failed: {e})")
        return False


def fmt_rm(v):
    return f"RM{int(v):,}" if v else None


def message(p, due, late):
    who = f"@{p['ig']}" if p.get("ig") else "an Instagram lead"
    name = p.get("name") or ""
    head = f"⏰ Reply later: {who}" + (f" ({name})" if name and name.lstrip("@") != p.get("ig") else "")
    if late:
        head += " — still waiting"
    facts = []
    if p.get("income"):
        com = p.get("commitments")
        facts.append(f"{fmt_rm(p['income'])} nett" + (f", commitments {fmt_rm(com)}/mo" if com else
                                                     (", no commitments" if com == 0 else ", commitments not asked yet")))
    if p.get("budget"):
        facts.append(f"budget {fmt_rm(p['budget'])}")
    if p.get("areas") and p["areas"] != "any":
        facts.append(p["areas"])
    lines = [head]
    if p.get("ask"):
        lines.append(f"Asked: {p['ask']}")
    if facts:
        lines.append(" · ".join(facts))
    if p.get("stage") or p.get("nextStep"):
        lines.append("Stage: " + " · ".join(x for x in (p.get("stage"), p.get("nextStep")) if x))
    if p.get("files"):
        lines.append("Ready to send: " + ", ".join(p["files"]) + " (send on WhatsApp; IG can't take PDFs)")
    lines.append("")
    if p.get("ig"):
        lines.append(f"Open the chat: https://ig.me/m/{urllib.parse.quote(p['ig'])}")
    lines.append(f"Matcher (log it after replying): {MATCHER}")
    lines.append("Draft reply is in the next message. Nothing is sent to the lead until you send it.")
    return "\n".join(lines)


def load_file(path):
    if not path or not os.path.exists(path) or not os.path.getsize(path):
        return {"leads": []}
    try:
        return json.load(open(path, encoding="utf-8"))
    except json.JSONDecodeError:
        return {"leads": []}


def send(path=OUT, dry=False):
    data, now = load_file(path), now_myt()
    sent = json.load(open(SENT, encoding="utf-8")) if os.path.exists(SENT) else {}
    pem = os.environ.get("LEADS_PRIVATE_KEY", "").strip()
    count = 0
    for r in data.get("leads", []):
        due = dt.datetime.fromisoformat(r["due"])
        if due > now:
            continue
        key = f"{r['id']}|{r['due']}"
        last = sent.get(key)
        late = False
        if last:
            lastd = dt.datetime.fromisoformat(last)
            if not (now - due >= dt.timedelta(hours=RENAG_AFTER_H) and now.hour >= 9 and lastd.date() < now.date()):
                continue
            late = True
        p = None
        if pem:
            try:
                p = decrypt(r["k"], r["c"], pem)
            except Exception as e:
                print(f"  could not decrypt {r['id']}: {e}")
        if p:
            text, draft = message(p, r["due"], late), p.get("draft") or ""
        else:
            text = (f"⏰ An Instagram lead is due for a reply (due {due.strftime('%-d %b, %-I:%M %p')}).\n"
                    f"Details are locked: add the LEADS_PRIVATE_KEY secret to see them here.\n"
                    f"Open the Matcher Today list: {MATCHER}")
            draft = ""
        print(f"lead {r['id']} due {r['due']}{' (again)' if late else ''}")
        if dry:
            print(text + ("\n--- draft ---\n" + draft if draft else ""))
        else:
            ok = tg(text)
            if draft:
                tg(draft)
            if not ok:
                continue
        sent[key] = now.isoformat(timespec="minutes")
        count += 1
    cutoff = now - dt.timedelta(days=30)
    sent = {k: v for k, v in sent.items() if dt.datetime.fromisoformat(v) >= cutoff}
    if not dry:
        with open(SENT, "w", encoding="utf-8") as f:
            json.dump(sent, f, indent=1, sort_keys=True)
            f.write("\n")
    print(f"{count} reminder(s) sent")


def show(path=OUT):
    pem = os.environ.get("LEADS_PRIVATE_KEY", "").strip()
    for r in load_file(path).get("leads", []):
        print(r["id"], r["due"], json.dumps(decrypt(r["k"], r["c"], pem), ensure_ascii=False) if pem else "(locked)")


def arg(name, default=None):
    a = sys.argv
    return a[a.index(name) + 1] if name in a and a.index(name) + 1 < len(a) else default


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "pack" and len(sys.argv) > 2:
        pack(sys.argv[2], arg("--prev"), arg("--out", OUT), arg("--pub", PUB))
    elif cmd == "send":
        send(arg("--file", OUT), "--dry-run" in sys.argv)
    elif cmd == "show":
        show(arg("--file", OUT))
    else:
        print(__doc__)
        sys.exit(2)
