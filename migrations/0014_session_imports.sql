-- 0014: which imports a chat is working from.
--
-- Data is the company's (0013), and every chat could read all of it. That is right for a
-- workspace and wrong for a conversation: a chat about this month's sales should not be
-- planned over a file imported for something else months ago.
--
-- The choice is per chat, not per import, so this is a join table rather than a column on
-- raw.import_event: the same file can be used by several chats, and dropping a chat must
-- not touch the file.
--
-- imports_chosen separates "nobody has chosen yet" from "chosen nothing". Without it an
-- empty selection and an untouched chat look the same, so Clear all would silently mean
-- use everything. A chat that has never chosen reads the whole workspace, which is what
-- every chat does today; once chosen, it reads exactly its rows, even if there are none.

CREATE TABLE IF NOT EXISTS core.session_import (
  company_id  uuid        NOT NULL REFERENCES core.company(id) ON DELETE CASCADE,
  session_id  uuid        NOT NULL REFERENCES core.chat_session(id) ON DELETE CASCADE,
  import_id   uuid        NOT NULL,
  added_at    timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (session_id, import_id)
);

CREATE INDEX IF NOT EXISTS session_import_company_idx ON core.session_import (company_id, session_id);

-- Same shape as every other company-scoped table in 0005: app_api sees only its own
-- company; the worker owns the table and filters by company_id in code.
ALTER TABLE core.session_import ENABLE ROW LEVEL SECURITY;
GRANT SELECT, INSERT, UPDATE, DELETE ON core.session_import TO app_api;
DROP POLICY IF EXISTS tenant_isolation ON core.session_import;
CREATE POLICY tenant_isolation ON core.session_import TO app_api
  USING (company_id = meta.current_company())
  WITH CHECK (company_id = meta.current_company());

ALTER TABLE core.chat_session ADD COLUMN IF NOT EXISTS imports_chosen boolean NOT NULL DEFAULT false;
