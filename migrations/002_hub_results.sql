-- Raw ACK / REJ files written by the hub (including ones for changes we did not send).
CREATE TABLE hub_change_results (
  id BIGSERIAL PRIMARY KEY,
  store_id TEXT NOT NULL, change_id TEXT NOT NULL,
  kind TEXT NOT NULL CHECK (kind IN ('ACK','REJ')),
  result TEXT NOT NULL, processed_local TIMESTAMP NOT NULL,
  error_code TEXT, message TEXT,
  items JSONB NOT NULL DEFAULT '[]',
  source_file_id BIGINT REFERENCES import_files,
  UNIQUE (store_id, change_id, kind, processed_local)
);
CREATE UNIQUE INDEX flags_dedupe ON import_flags (COALESCE(store_id,''), COALESCE(txn_seq,0), kind, COALESCE(detail,''));
