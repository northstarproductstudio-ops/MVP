-- 0011 (phase 3): what the screens need from the schema.
--
-- One change. The archive action on /links closes a link's validity window by setting
-- valid_to to today, and 0008 wrote the window check as valid_to > valid_from — so a link
-- created today could not be archived today. The window is half-open, [valid_from,
-- valid_to), so valid_to = valid_from is a window that was never in effect, which is
-- exactly what "created by mistake, archived straight away" means. Relax the check to >=.
--
-- Found by the archive test, not by reading: it is the first thing in the build that
-- closes a window it also opened.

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
    EXECUTE format('ALTER TABLE %s DROP CONSTRAINT %I', r.tbl, r.conname);
    EXECUTE format('ALTER TABLE %s ADD CONSTRAINT %I CHECK (valid_to IS NULL OR valid_to >= valid_from)',
                   r.tbl, r.conname);
  END LOOP;
END$$;
