-- Undo 0014. With neither the table nor the flag, every chat goes back to reading all of
-- the company's imports, which is the behaviour from before it.
DROP TABLE IF EXISTS core.session_import;
ALTER TABLE core.chat_session DROP COLUMN IF EXISTS imports_chosen;
