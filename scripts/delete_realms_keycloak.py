#!/usr/bin/env python3
"""
Phase 1 — delete realms DIRECTLY from Keycloak (decoupled from the account DB).

For each realm name in realm.txt:
    DELETE https://digit-lts.digit.org/keycloak/admin/realms/<realm>

The keep-list (master, citizen, CITIZEN, PGGG, FO5) is ALWAYS skipped, even if it
appears in the input file — defense in depth so a protected realm can never be
deleted.

DRY RUN by default: prints what WOULD be deleted, sends no DELETE. Pass --execute
to actually delete.

AUTH — two options:
  1. Paste a token:   export KC_TOKEN='eyJ...'              (simple; may expire mid-run)
  2. Auto-refresh:    export KC_USER='admin'                (robust for long runs)
                      export KC_PASS='...'
                      export KC_CLIENT='admin-cli'          (optional, default admin-cli)
  If KC_USER/KC_PASS are set they take priority and the script refreshes the
  token automatically when it expires (HTTP 401).

Usage:
    export KC_TOKEN='eyJ...'
    python3 delete_realms_keycloak.py                 # dry run
    python3 delete_realms_keycloak.py --execute       # real deletes
"""
import argparse
import os
import sys
import time
from urllib.parse import quote

import requests

# Base URL of Keycloak. Override with the KC_BASE_URL env var, e.g.
#   export KC_BASE_URL='https://<your-host>/keycloak'
KC_BASE = os.environ.get("KC_BASE_URL", "https://<your-host>/keycloak")
ADMIN_REALMS = f"{KC_BASE}/admin/realms"
TOKEN_URL = f"{KC_BASE}/realms/master/protocol/openid-connect/token"

INPUT_FILE = "realm.txt"
FAILED_FILE = "failed_realm_kc.md"
DELETED_LOG = "deleted_realm_kc.log"   # one realm per line; skipped on re-run (resume)
TIMEOUT = 30

# Hard safety net: these are NEVER deleted, regardless of the input file.
KEEP = {"master", "citizen", "CITIZEN", "PGGG", "FO5"}


def parse_realms(path):
    """Read 'index,realm' lines (skip 'Total objects' header). Returns list of realm names."""
    realms = []
    with open(path, encoding="utf-8") as f:
        for raw in f:
            line = raw.strip()
            if not line or line.lower().startswith("total objects"):
                continue
            parts = line.split(",", 1)
            realm = parts[1].strip() if len(parts) == 2 else parts[0].strip()
            if realm:
                realms.append(realm)
    return realms


def load_done(path):
    try:
        with open(path, encoding="utf-8") as f:
            return {ln.strip() for ln in f if ln.strip()}
    except FileNotFoundError:
        return set()


class Auth:
    """Holds the bearer token; refreshes from credentials when available."""
    def __init__(self):
        self.user = os.environ.get("KC_USER")
        self.passwd = os.environ.get("KC_PASS")
        self.client = os.environ.get("KC_CLIENT", "admin-cli")
        self.token = os.environ.get("KC_TOKEN")
        self.can_refresh = bool(self.user and self.passwd)
        if not self.token and not self.can_refresh:
            sys.exit("No auth: set KC_TOKEN, or set KC_USER and KC_PASS for auto-refresh.")
        if self.can_refresh:
            self.refresh()

    def refresh(self):
        if not self.can_refresh:
            sys.exit("Token expired (401) and KC_USER/KC_PASS not set — cannot refresh. "
                     "Re-export a fresh KC_TOKEN.")
        data = {
            "grant_type": "password",
            "client_id": self.client,
            "username": self.user,
            "password": self.passwd,
        }
        r = requests.post(TOKEN_URL, data=data, timeout=TIMEOUT)
        if r.status_code != 200:
            sys.exit(f"Token fetch failed HTTP {r.status_code}: {r.text[:300]}")
        self.token = r.json().get("access_token")
        if not self.token:
            sys.exit(f"Token fetch returned no access_token: {r.text[:300]}")
        print("  (obtained fresh admin token)")

    def header(self):
        return {"Authorization": f"Bearer {self.token}"}


def delete_realm(session, auth, realm):
    """Return (True, None) on success, (False, error_str) on failure."""
    url = f"{ADMIN_REALMS}/{quote(realm, safe='')}"
    for attempt in (1, 2):  # one retry after a token refresh
        try:
            r = session.delete(url, headers=auth.header(), timeout=TIMEOUT)
        except requests.RequestException as e:
            return False, f"DELETE request failed: {e}"
        if r.status_code in (200, 204):
            return True, None
        if r.status_code == 404:
            return False, "realm not found in Keycloak (404)"
        if r.status_code == 401 and attempt == 1 and auth.can_refresh:
            auth.refresh()
            continue
        return False, f"HTTP {r.status_code}: {r.text[:200]}"
    return False, "HTTP 401 after token refresh"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--execute", action="store_true", help="actually send DELETE (default: dry run)")
    ap.add_argument("--input", default=INPUT_FILE)
    ap.add_argument("--delay", type=float, default=0.15)
    args = ap.parse_args()

    realms = parse_realms(args.input)
    done = load_done(DELETED_LOG)
    mode = "EXECUTE" if args.execute else "DRY RUN"

    auth = Auth() if args.execute else (Auth() if (os.environ.get("KC_TOKEN") or os.environ.get("KC_USER")) else None)

    print(f"[{mode}] {len(realms)} realms in input; keep-list protected: {sorted(KEEP)}")
    print(f"({len(done)} already deleted in a previous run will be skipped)\n")

    failures = []
    deleted = 0
    skipped_keep = 0
    skipped_done = 0

    session = requests.Session()

    for i, realm in enumerate(realms, 1):
        if realm in KEEP:
            skipped_keep += 1
            print(f"[{i}/{len(realms)}] {realm:<30} PROTECTED (keep-list) — skipped")
            continue
        if realm in done:
            skipped_done += 1
            continue

        if not args.execute:
            # In dry run without auth we just show intent; with auth we still don't call DELETE.
            print(f"[{i}/{len(realms)}] {realm:<30} WOULD DELETE")
            continue

        ok, err = delete_realm(session, auth, realm)
        if ok:
            print(f"[{i}/{len(realms)}] {realm:<30} DELETED")
            deleted += 1
            with open(DELETED_LOG, "a", encoding="utf-8") as f:
                f.write(realm + "\n")
        else:
            print(f"[{i}/{len(realms)}] {realm:<30} FAILED -> {err}")
            failures.append((realm, err))
        time.sleep(args.delay)

    if failures:
        with open(FAILED_FILE, "w", encoding="utf-8") as f:
            f.write(f"# Failed Keycloak realm deletes ({mode})\n\n")
            f.write(f"Total failed: {len(failures)}\n\n")
            f.write("| Realm | Reason |\n|---|---|\n")
            for realm, reason in failures:
                f.write(f"| {realm} | {reason.replace('|', '\\|')} |\n")

    print("\n" + "=" * 50)
    print(f"Mode:               {mode}")
    print(f"Input realms:       {len(realms)}")
    print(f"Protected (keep):   {skipped_keep}")
    print(f"Skipped (done):     {skipped_done}")
    if args.execute:
        print(f"Deleted:            {deleted}")
        print(f"Failed:             {len(failures)}" + (f"  -> {FAILED_FILE}" if failures else ""))
    else:
        print(f"Would delete:       {len(realms) - skipped_keep - skipped_done}")


if __name__ == "__main__":
    main()
