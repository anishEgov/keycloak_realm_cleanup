-- Phase 2: clean the account DB (public.tenant_v1), decoupled from Keycloak.
--
-- tenant_v1 has NO foreign keys referencing it, so a direct DELETE is safe:
-- nothing blocks on a constraint and nothing is orphaned at the referential level.
--
-- Adjust the keep-list in the WHERE clause to the codes you want to preserve.
-- Run against the accounts DB, e.g.:
--   psql -h <host> -U <user> -d <db> -f cleanup_tenant_v1.sql

-- 1. Back up the table first (fully recoverable). Rename the suffix per run.
DROP TABLE IF EXISTS public.tenant_v1_backup;
CREATE TABLE public.tenant_v1_backup AS SELECT * FROM public.tenant_v1;

-- 2. Sanity check: how many rows total, how many would be kept/deleted.
SELECT count(*) AS total_rows FROM public.tenant_v1;
SELECT count(*) AS would_keep
  FROM public.tenant_v1
 WHERE upper(code) IN ('PGGG','FO5','MASTER','CITIZEN');

-- 3. Delete everything except the keep-list, inside a transaction so you can
--    verify the count before committing.
BEGIN;

DELETE FROM public.tenant_v1
 WHERE upper(code) NOT IN ('PGGG','FO5','MASTER','CITIZEN');

-- verify: expect only the keep-list codes to remain
SELECT code, name FROM public.tenant_v1 ORDER BY code;

-- If the result looks right:
COMMIT;
-- otherwise:
-- ROLLBACK;

-- 4. To restore from the backup if needed:
--   INSERT INTO public.tenant_v1 SELECT * FROM public.tenant_v1_backup
--   WHERE code NOT IN (SELECT code FROM public.tenant_v1);
