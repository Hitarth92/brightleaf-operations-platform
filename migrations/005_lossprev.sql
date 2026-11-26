CREATE TABLE loss_summaries (
  store_id TEXT NOT NULL, business_date DATE NOT NULL,
  generated_by TEXT NOT NULL, fallback_reason TEXT,
  payload JSONB NOT NULL, generated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (store_id, business_date)
);
