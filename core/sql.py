"""Shared SQL fragments.

0010 split raw.dataset into raw.inbox_file (the file) and raw.import_event (one attempt
at importing it), and did not leave a compatibility view behind. Readers that want both
halves join them; this is that join, written once, with the column names the API already
returns so the join is the only thing that changed.
"""

from __future__ import annotations

# Use as:  f"SELECT ... FROM ({IMPORT_ROW}) i WHERE i.id = %s"
IMPORT_ROW = """
SELECT e.import_id AS id, e.company_id, e.session_id, e.started_at AS created_at, e.finished_at,
       e.status, e.template AS file_type, e.module, e.mode, e.rows_read, e.rows_written,
       e.rows_rejected, e.warnings, e.proposal, e.progress, e.error, e.mapping_version_id,
       f.inbox_file_id, f.original_filename AS file_name, f.byte_size AS file_size,
       f.content_sha256, f.storage_key, f.detection_score AS type_score,
       f.detection_source AS type_source, f.uploaded_at
FROM raw.import_event e
JOIN raw.inbox_file f ON f.inbox_file_id = e.inbox_file_id
"""


# Imports the workspace has hidden. A hidden import keeps its rows and its history; the
# app simply stops counting it -- no plan reads it, no snapshot includes it, and it is not
# offered for mapping. The set lives in the company's config version, so hiding is
# versioned and reversible like every other setting and needs no new column.
#
# The company has to be named explicitly. Only the API runs inside tenant_transaction, so
# meta.current_company() is NULL in the worker, and defaulting to it there silently
# matched the global config instead -- an empty list, so nothing was hidden from a plan.
#
#   API    f"... AND i.id::text <> ALL ({excluded_imports()})"
#   worker f"... AND i.id::text <> ALL ({excluded_imports('%s::uuid')})"  + company_id arg
def excluded_imports(company: str = "meta.current_company()") -> str:
    return f"""
coalesce((SELECT array(SELECT jsonb_array_elements_text(cv.config->'imports'->'excluded'))
          FROM meta.config_version cv
          WHERE cv.company_id = {company} OR cv.company_id IS NULL
          ORDER BY (cv.company_id IS NULL), cv.created_at DESC
          LIMIT 1), '{{}}')
"""


# Back-compat for call sites that run inside tenant_transaction.
EXCLUDED_IMPORTS = excluded_imports()


# The imports a chat is working from. A chat that has never chosen reads the whole
# workspace; once it has, it reads exactly what it picked, even if that is nothing.
# Pair it with EXCLUDED_IMPORTS: hidden files stay hidden whatever a chat selects.
#
#   API    f"... AND {session_scope('%(sid)s')}"
#   worker f"... AND {session_scope('%s::uuid')}"   + session_id arg (twice)
def session_scope(session: str) -> str:
    return f"""(
  NOT (SELECT coalesce(bool_or(s.imports_chosen), false) FROM core.chat_session s WHERE s.id = {session})
  OR i.id IN (SELECT si.import_id FROM core.session_import si WHERE si.session_id = {session})
)"""
