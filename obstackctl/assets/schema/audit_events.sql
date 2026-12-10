CREATE TABLE IF NOT EXISTS audit_events (
  occurred_at TIMESTAMP(6) NOT NULL TIME INDEX,
  tenant_id STRING NOT NULL,
  producer STRING NOT NULL,
  event_id BIGINT NOT NULL SKIPPING INDEX,
  event_action STRING INVERTED INDEX,
  actor_id STRING,
  target_id STRING SKIPPING INDEX,
  event_detail STRING,
  recorded_name STRING,
  PRIMARY KEY (tenant_id, producer, event_id)
) ENGINE=mito WITH ('merge_mode'='last_row');
