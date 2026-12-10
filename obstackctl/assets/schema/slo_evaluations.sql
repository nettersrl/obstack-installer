CREATE TABLE IF NOT EXISTS slo_evaluations (
  measured_at TIMESTAMP(3) NOT NULL TIME INDEX,
  tenant_id STRING NOT NULL,
  slo_id STRING NOT NULL,
  revision BIGINT NOT NULL,
  state STRING NOT NULL,
  burn_5m DOUBLE,
  burn_1h DOUBLE,
  burn_30m DOUBLE,
  burn_6h DOUBLE,
  PRIMARY KEY (tenant_id, slo_id)
) ENGINE=mito WITH ('ttl'='30d', 'merge_mode'='last_row');
