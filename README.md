# Keycloak + Account tenant cleanup

Tooling to bulk-delete tenants/realms from a DIGIT-style environment, cleaning
**Keycloak** and the **accounts database** as two *independent* sources of truth.

## Why decoupled?

The accounts API deletes a Keycloak realm and its account together. That breaks
in two common situations:

- a **realm exists in Keycloak but has no account row**, and
- an **account row exists but its realm is already gone from Keycloak**.

It also resolves tenants via a **substring** name search (`?name=PGG` matches
`PGGG`, `PGGG1`, …), which is dangerous for a keep-list.

So this tooling cleans each store separately and by **exact match**:

1. **Phase 1 — Keycloak:** delete each realm directly via the admin API
   (`DELETE /admin/realms/{realm}` — exact name in the URL path).
2. **Phase 2 — Account DB:** delete the matching rows from `public.tenant_v1`
   directly (exact `code` match), independent of Keycloak.

A **keep-list** protects realms/accounts that must never be deleted (e.g.
`master`, `citizen`, `CITIZEN`, `PGGG`, `FO5`).

## Layout

```
scripts/
  extract_realms.py              # parse a Keycloak realm-export JSON array -> index,realm list
  delete_realms_keycloak.py      # Phase 1: delete realms directly from Keycloak (recommended)
  delete_realms_accounts_api.py  # alternative: delete via the accounts API (substring caveat)
sql/
  cleanup_tenant_v1.sql          # Phase 2: backup + delete from the account DB
data/                            # (gitignored) realm exports, DB dumps — NEVER commit
logs/                            # (gitignored) run logs, dry-run output, resume logs
```

## Requirements

- Python 3 with `requests` (`pip install requests`)
- `kubectl` / `psql` access to the accounts DB (Phase 2)
- A Keycloak admin user that can manage realms

## Configuration (no secrets in code)

All endpoints and credentials come from environment variables:

```bash
export KC_BASE_URL='https://<your-host>/keycloak'   # Keycloak base
export ACCOUNTS_BASE='https://<your-host>'          # accounts service base (only for the API variant)

# Auth — option A: paste a short-lived token (expires ~5 min)
export KC_TOKEN='eyJ...'

# Auth — option B (recommended for long runs): auto-refresh from credentials
export KC_USER='<admin-user>'
export KC_PASS='<admin-pass>'
export KC_CLIENT='admin-cli'                         # optional, default admin-cli
```

> Realm deletes are slow server-side (seconds each) and a run over hundreds of
> realms easily outlives a 5-minute token. Use **option B** so the script fetches
> and refreshes tokens automatically.

## Usage

### 1. Extract the realm list

```bash
python3 scripts/extract_realms.py path/to/realm-export.json > logs/realm.txt
```

Produces `index,realm` lines. Remove the keep-list rows you want to preserve.

### 2. Phase 1 — delete realms from Keycloak

```bash
# dry run first — prints what WOULD be deleted, sends no DELETE
python3 scripts/delete_realms_keycloak.py --input logs/realm.txt

# real deletes (auto-refresh via KC_USER/KC_PASS)
python3 scripts/delete_realms_keycloak.py --input logs/realm.txt --execute
```

- The keep-list is **hard-coded** in the script as a safety net and always skipped.
- Successful deletes are appended to `deleted_realm_kc.log` — re-running **resumes**
  and skips what's already done.
- Failures are written to `failed_realm_kc.md` (e.g. `404` = realm wasn't in Keycloak).

### 3. Phase 2 — delete accounts from the DB

Review and edit the keep-list in `sql/cleanup_tenant_v1.sql`, then:

```bash
psql -h <host> -U <user> -d <db> -f sql/cleanup_tenant_v1.sql
```

It backs up `tenant_v1` first, deletes everything except the keep-list inside a
transaction, and prints the remaining rows so you can `COMMIT` or `ROLLBACK`.

## Safety notes

- **Dry run before every live run.** Both phases default to non-destructive.
- **The keep-list is enforced in two places** (script constant + SQL WHERE clause).
- **Never commit `data/` or `logs/`** — realm exports contain client secrets,
  signing keys and SMTP credentials; DB dumps contain PII. `.gitignore` covers these.
- Phase 2 backs up the table; keep the backup until you've confirmed the result.
