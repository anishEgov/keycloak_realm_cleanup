#!/usr/bin/env python3
"""
Delete DIGIT accounts/tenants by realm name.

For each realm name in realm.txt:
  1. GET  /accounts/v3/tenants?name=<realm>   -> resolve tenant id
  2. DELETE /accounts/v3/tenants/<id>         -> delete account (which deletes the keycloak realm)

Anything that can't be resolved (not found / ambiguous) or that errors during
delete is recorded in failed_realm.md so it can be handled manually.

DRY RUN by default: it does every GET lookup and prints what WOULD be deleted,
but sends NO DELETE. Pass --execute to actually delete.

Usage:
    python3 delete_realms.py                 # dry run
    python3 delete_realms.py --execute       # real deletes
    python3 delete_realms.py --execute --delay 0.3
"""
import argparse
import os
import sys
import time
from urllib.parse import quote

import requests

# Base URL of the accounts service. Override with the ACCOUNTS_BASE env var, e.g.
#   export ACCOUNTS_BASE='https://<your-host>'
ACCOUNTS_BASE = os.environ.get("ACCOUNTS_BASE", "https://<your-host>")
BASE = f"{ACCOUNTS_BASE}/accounts/v3/tenants"
INPUT_FILE = "realm.txt"
FAILED_FILE = "failed_realm.md"
DELETED_LOG = "deleted_realm.log"   # one realm per line; used to skip on re-run (resume)
TIMEOUT = 30


def parse_realms(path):
    """Read 'index,realm' lines (skipping the 'Total objects:' header). Returns list of realm names."""
    realms = []
    with open(path, encoding="utf-8") as f:
        for raw in f:
            line = raw.strip()
            if not line or line.lower().startswith("total objects"):
                continue
            # format: <index>,<realm name>
            parts = line.split(",", 1)
            if len(parts) != 2:
                # no index prefix -> treat whole line as the realm name
                realm = parts[0].strip()
            else:
                realm = parts[1].strip()
            if realm:
                realms.append(realm)
    return realms


def load_already_deleted(path):
    try:
        with open(path, encoding="utf-8") as f:
            return {ln.strip() for ln in f if ln.strip()}
    except FileNotFoundError:
        return set()


def lookup(session, realm):
    """Return (tenants_list, None) on success, or (None, error_str) on HTTP/JSON failure."""
    url = f"{BASE}?name={quote(realm, safe='')}"
    try:
        r = session.get(url, timeout=TIMEOUT)
    except requests.RequestException as e:
        return None, f"GET request failed: {e}"
    if r.status_code != 200:
        return None, f"GET returned HTTP {r.status_code}: {r.text[:200]}"
    try:
        data = r.json()
    except ValueError:
        return None, f"GET returned non-JSON: {r.text[:200]}"
    return data.get("tenants", []) or [], None


def delete_tenant(session, tenant_id):
    """Return (True, None) on success or (False, error_str)."""
    url = f"{BASE}/{tenant_id}"
    try:
        r = session.delete(url, timeout=TIMEOUT)
    except requests.RequestException as e:
        return False, f"DELETE request failed: {e}"
    if r.status_code in (200, 202, 204):
        return True, None
    return False, f"DELETE returned HTTP {r.status_code}: {r.text[:200]}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--execute", action="store_true", help="actually send DELETE requests (default: dry run)")
    ap.add_argument("--input", default=INPUT_FILE)
    ap.add_argument("--delay", type=float, default=0.2, help="seconds to wait between realms")
    args = ap.parse_args()

    realms = parse_realms(args.input)
    done = load_already_deleted(DELETED_LOG)
    mode = "EXECUTE" if args.execute else "DRY RUN"

    print(f"[{mode}] {len(realms)} realms to process "
          f"({len(done)} already deleted in a previous run will be skipped)\n")

    failures = []   # (realm, error)
    deleted = 0
    skipped = 0

    session = requests.Session()

    for i, realm in enumerate(realms, 1):
        if realm in done:
            skipped += 1
            continue

        tenants, err = lookup(session, realm)
        if err is not None:
            print(f"[{i}/{len(realms)}] {realm:<30} LOOKUP ERROR -> {err}")
            failures.append((realm, err))
            time.sleep(args.delay)
            continue

        if len(tenants) == 0:
            msg = "not found (no tenant returned for this name)"
            print(f"[{i}/{len(realms)}] {realm:<30} {msg}")
            failures.append((realm, msg))
            time.sleep(args.delay)
            continue

        # The ?name= filter is a SUBSTRING match, so it can return unrelated
        # tenants (e.g. name=PGG also returns PGGG, PGGG1). Pick only the tenant
        # whose code exactly equals the realm name (case-sensitive). This protects
        # the keep-list and avoids deleting the wrong tenant.
        exact = [t for t in tenants if t.get("code") == realm]

        if len(exact) == 0:
            others = [t.get("code") for t in tenants]
            msg = f"no exact code match (name= returned {len(tenants)} other tenants: {others})"
            print(f"[{i}/{len(realms)}] {realm:<30} {msg}")
            failures.append((realm, msg))
            time.sleep(args.delay)
            continue

        if len(exact) > 1:
            ids = [t.get("id") for t in exact]
            msg = f"ambiguous - {len(exact)} tenants share code '{realm}', ids={ids} (skipped, resolve manually)"
            print(f"[{i}/{len(realms)}] {realm:<30} {msg}")
            failures.append((realm, msg))
            time.sleep(args.delay)
            continue

        tenant_id = exact[0].get("id")
        if not tenant_id:
            msg = f"tenant returned without an id: {exact[0]}"
            print(f"[{i}/{len(realms)}] {realm:<30} {msg}")
            failures.append((realm, msg))
            time.sleep(args.delay)
            continue

        if not args.execute:
            print(f"[{i}/{len(realms)}] {realm:<30} WOULD DELETE id={tenant_id}")
            time.sleep(args.delay)
            continue

        ok, derr = delete_tenant(session, tenant_id)
        if ok:
            print(f"[{i}/{len(realms)}] {realm:<30} DELETED id={tenant_id}")
            deleted += 1
            with open(DELETED_LOG, "a", encoding="utf-8") as f:
                f.write(realm + "\n")
        else:
            print(f"[{i}/{len(realms)}] {realm:<30} DELETE FAILED id={tenant_id} -> {derr}")
            failures.append((realm, f"id={tenant_id}: {derr}"))

        time.sleep(args.delay)

    # write failures
    if failures:
        with open(FAILED_FILE, "w", encoding="utf-8") as f:
            f.write(f"# Failed realms ({mode})\n\n")
            f.write(f"Total failed/unresolved: {len(failures)}\n\n")
            f.write("| Realm | Reason |\n|---|---|\n")
            for realm, reason in failures:
                safe = reason.replace("|", "\\|").replace("\n", " ")
                f.write(f"| {realm} | {safe} |\n")

    print("\n" + "=" * 50)
    print(f"Mode:            {mode}")
    print(f"Processed:       {len(realms)}")
    print(f"Skipped (done):  {skipped}")
    if args.execute:
        print(f"Deleted:         {deleted}")
    print(f"Failed/unresolved: {len(failures)}  -> see {FAILED_FILE}" if failures else "Failed/unresolved: 0")


if __name__ == "__main__":
    main()
