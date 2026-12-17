"""Force-test access-token auto-refresh, then prove the new token chats.

Backs up session/token.json (local only, contains secrets), expires the cached
access token on record, and calls load_auth() so the normal HTTP refresh path
must mint a fresh one. Prints only booleans/lengths/timestamps — never token
values. Restores nothing: the refreshed snapshot replaces the backup copy
(that is the point — subsequent runs use the new family/member).

Run:  python probe_refresh.py
"""

import json
import shutil
import sys
import time
from pathlib import Path

TOKEN = Path("session/token.json")
BACKUP = TOKEN.with_suffix(".json.bak")


def describe(tag, d):
    print(f"{tag}: access_len={len(d.get('access_token') or '')} "
          f"refresh={'yes' if d.get('refresh_token') else 'NO'} "
          f"oid={'yes' if d.get('oid') else 'NO'} "
          f"expires_in_min={(d.get('expires_at', 0) - time.time()) / 60:.0f}")


def main():
    if not TOKEN.exists():
        print("session/token.json missing — run `python -m copilot login` first.")
        return 1
    original = json.loads(TOKEN.read_text(encoding="utf-8"))
    describe("before", original)

    shutil.copyfile(TOKEN, BACKUP)
    print(f"backup written: {BACKUP} (contains secrets — keep local, do not share)")

    forced = dict(original)
    forced["expires_at"] = time.time() - 60
    forced["saved_at"] = 0
    TOKEN.write_text(json.dumps(forced, indent=2), encoding="utf-8")

    from copilot.auth import load_auth

    renewed = load_auth(auto_login=False)
    describe("after refresh", renewed)
    changed = renewed.get("access_token") != original.get("access_token")
    rotated = renewed.get("refresh_token") not in (None, original.get("refresh_token"))
    print(f"access token changed: {changed}; refresh token rotated: {rotated}")
    if not changed:
        print("FAIL: load_auth returned the same (expired) access token.")
        return 1

    from copilot.client import CopilotClient

    reply = CopilotClient(interactive_clear=False).chat(
        "Reply with exactly one word: pong", timeout=90)
    ok = "pong" in reply.text.lower()
    print(f"chat with refreshed token: {'OK' if ok else 'FAILED'} -> {reply.text[:80]!r}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
