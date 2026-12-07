-- 0013: an import belongs to the company, not to a conversation.
--
-- Uploading used to require a chat, because raw.import_event.session_id was NOT NULL. That
-- made "add data" and "start a conversation" the same action, and it is why the Import Data
-- screen had to create a chat before it could accept a file.
--
-- Since the workspace became company-wide, the session on an import only records where it
-- happened to be uploaded. Keep it for the imports that have one, allow it to be absent for
-- the rest.
--
-- meta.job_queue.session_id stays NOT NULL: a job is claimed under a per-chat advisory lock
-- (worker/queue.py), so a sessionless import's job still needs a session to serialise on.
-- The API passes the company's oldest chat for that, which is a queue detail, not ownership.

ALTER TABLE raw.import_event ALTER COLUMN session_id DROP NOT NULL;
