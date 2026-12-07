-- 0012 (phase 4): the run record, the frozen slice, and exports as artifacts.
--
-- plan_run and plan_snapshot_* already exist under other names, so this reshapes rather
-- than adds: meta.workflow_run is the run (it already carries workflow_version_id,
-- config_version_id, as_of, started_at and status; only "agent on/off" was missing) and
-- meta.workspace_snapshot plus its parquet is the frozen slice. Creating plan_run beside
-- workflow_run would be the parallel schema the brief forbids.
--
-- What is genuinely new is core.export_artifact. Until now an export was a download: a
-- file streamed on request, with no row, no checksum and no way to say whether anyone
-- received it.

-- ----------------------------------------------------------------------- the run
-- Whether the planning agent was on changes the numbers, so it belongs on the run and not
-- only in the config version.

ALTER TABLE meta.workflow_run
  ADD COLUMN agent_enabled boolean;

UPDATE meta.workflow_run r SET agent_enabled = coalesce(
  (SELECT (v.config #> '{agent,enabled}')::text = 'true'
   FROM meta.config_version v WHERE v.id = r.config_version_id), false);

-- ------------------------------------------------------------ the frozen slice is frozen
-- "Immutable" said by a comment is a wish; said by a trigger it is a fact. Nothing in the
-- codebase updates or deletes a snapshot today, so this costs nothing and keeps it that way.

CREATE OR REPLACE FUNCTION meta.snapshot_is_immutable() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
  RAISE EXCEPTION 'meta.workspace_snapshot is immutable: a run reads the slice it was given';
END$$;

CREATE TRIGGER workspace_snapshot_immutable
  BEFORE UPDATE OR DELETE ON meta.workspace_snapshot
  FOR EACH ROW EXECUTE FUNCTION meta.snapshot_is_immutable();

-- ------------------------------------------------------------------ order plan grain
-- A plan line is either per city or per DC, and a line that exists because an allocation
-- rule split a city total has to say so — otherwise nobody can tell a planned figure from
-- an apportioned one.

ALTER TABLE core.dp_output
  ADD COLUMN grain              text NOT NULL DEFAULT 'city' CHECK (grain IN ('city', 'dc')),
  ADD COLUMN allocation_rule_id uuid REFERENCES core.allocation_rule(rule_id),
  ADD COLUMN allocated          boolean NOT NULL DEFAULT false,
  ADD CONSTRAINT dp_output_allocated CHECK (allocated = (allocation_rule_id IS NOT NULL));

-- --------------------------------------------------------------------- export artifact
-- One row per generated file. The checksum is of the bytes, so regenerating from the same
-- snapshot and contract must reproduce it; a mismatch means something that should have
-- been frozen was not.
--
-- status moves generated -> delivered -> acknowledged | rejected. The columns exist; the
-- delivery machinery (workers, retries, acknowledgement polling) is explicitly out of
-- scope, so nothing in this codebase advances the status on its own.

CREATE TABLE core.export_artifact (
  export_id        uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  company_id       uuid NOT NULL,
  run_id           uuid NOT NULL REFERENCES meta.workflow_run(id) ON DELETE CASCADE,
  artifact_type    text NOT NULL CHECK (artifact_type IN ('plan_xlsx', 'reasoning_xlsx', 'reasoning_csv',
                                                          'order_plan_csv')),
  contract_version text NOT NULL,
  report_version   integer,
  generated_at     timestamptz NOT NULL DEFAULT now(),
  checksum         text NOT NULL,
  byte_size        bigint,
  storage_key      text,
  destination      text,
  consumer         text,
  status           text NOT NULL DEFAULT 'generated'
                   CHECK (status IN ('generating', 'generated', 'delivered', 'acknowledged', 'rejected')),
  delivered_at     timestamptz,
  rejection_reason text,
  requested_by     uuid
);
CREATE INDEX ON core.export_artifact (company_id, generated_at DESC);
CREATE INDEX ON core.export_artifact (run_id);
-- A duplicate request must return the job already running rather than start a second, so
-- at most one export of a type can be in flight per run and report version.
CREATE UNIQUE INDEX export_artifact_in_flight ON core.export_artifact
  (run_id, artifact_type, coalesce(report_version, -1)) WHERE status = 'generating';

DO $$
BEGIN
  ALTER TABLE core.export_artifact ENABLE ROW LEVEL SECURITY;
  GRANT SELECT, INSERT, UPDATE ON core.export_artifact TO app_api;
  DROP POLICY IF EXISTS tenant_isolation ON core.export_artifact;
  CREATE POLICY tenant_isolation ON core.export_artifact TO app_api
    USING (company_id = meta.current_company())
    WITH CHECK (company_id = meta.current_company());
END$$;
