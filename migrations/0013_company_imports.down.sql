-- Reverse 0013. An import with no chat has nowhere to go, so it is attached to the
-- company's oldest chat rather than deleted: the file and its rows are kept, and only
-- the fact that it was uploaded outside a conversation is lost.

UPDATE raw.import_event e SET session_id = (
  SELECT c.id FROM core.chat_session c WHERE c.company_id = e.company_id
  ORDER BY c.created_at LIMIT 1)
WHERE e.session_id IS NULL;

DELETE FROM raw.import_event WHERE session_id IS NULL;  -- a company with no chat at all

ALTER TABLE raw.import_event ALTER COLUMN session_id SET NOT NULL;
