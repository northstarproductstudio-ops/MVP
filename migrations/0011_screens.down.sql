-- Reverse 0011: put the window check back to strictly greater.
--
-- A window archived on the day it opened has valid_to = valid_from, which the stricter
-- check forbids, so those rows are pushed out by a day first. That is a change of data,
-- not just of schema: an archived-same-day link reads as having been valid for one day.

DO $$
DECLARE
  r record;
BEGIN
  FOR r IN
    SELECT c.conname, c.conrelid::regclass::text AS tbl
    FROM pg_constraint c
    WHERE c.contype = 'c'
      AND c.connamespace = 'core'::regnamespace
      AND pg_get_constraintdef(c.oid) LIKE '%valid_to%valid_from%'
  LOOP
    EXECUTE format('UPDATE %s SET valid_to = valid_from + 1 WHERE valid_to = valid_from', r.tbl);
    EXECUTE format('ALTER TABLE %s DROP CONSTRAINT %I', r.tbl, r.conname);
    EXECUTE format('ALTER TABLE %s ADD CONSTRAINT %I CHECK (valid_to IS NULL OR valid_to > valid_from)',
                   r.tbl, r.conname);
  END LOOP;
END$$;
