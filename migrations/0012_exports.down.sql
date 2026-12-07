-- Reverse 0012. Export artifact rows are lost: there is nowhere else to hold them.
-- Regenerating from the same snapshot reproduces the files, so nothing unrecoverable goes.

DROP TABLE core.export_artifact;

ALTER TABLE core.dp_output
  DROP CONSTRAINT dp_output_allocated,
  DROP COLUMN grain,
  DROP COLUMN allocation_rule_id,
  DROP COLUMN allocated;

DROP TRIGGER workspace_snapshot_immutable ON meta.workspace_snapshot;
DROP FUNCTION meta.snapshot_is_immutable();

ALTER TABLE meta.workflow_run DROP COLUMN agent_enabled;
