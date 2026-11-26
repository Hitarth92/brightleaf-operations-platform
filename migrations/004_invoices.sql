CREATE TABLE invoice_drafts (
  id BIGSERIAL PRIMARY KEY,
  file_name TEXT NOT NULL, sha256 TEXT NOT NULL, stored_path TEXT, mime TEXT,
  store_id TEXT, provider TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'DRAFT' CHECK (status IN ('DRAFT','NEEDS_MANUAL','SAVED')),
  extraction JSONB, issues JSONB NOT NULL DEFAULT '[]', matches JSONB NOT NULL DEFAULT '[]',
  error TEXT, purchase_id BIGINT REFERENCES purchases,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(), updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
ALTER TABLE purchase_lines ADD COLUMN handwritten_note TEXT;
ALTER TABLE purchase_lines ADD COLUMN match_status TEXT;
ALTER TABLE purchases ADD COLUMN printed_total NUMERIC(12,2);
