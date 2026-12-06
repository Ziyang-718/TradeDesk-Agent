BEGIN;

CREATE INDEX IF NOT EXISTS ix_inquiry_received
  ON inquiry(received_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS ix_decision_latest
  ON decision(inquiry_id, created_at DESC, id DESC);

COMMIT;
