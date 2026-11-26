-- Brightleaf Market operations platform: initial schema.
-- All money is NUMERIC(12,2); quantities NUMERIC(10,3). No floats anywhere.

CREATE TABLE stores (
  store_id   TEXT PRIMARY KEY,
  name       TEXT NOT NULL,
  address    TEXT, city TEXT, state TEXT,
  timezone   TEXT NOT NULL DEFAULT 'America/Los_Angeles'
);

CREATE TABLE devices (
  store_id     TEXT NOT NULL REFERENCES stores,
  device_id    TEXT NOT NULL,
  device_type  TEXT NOT NULL CHECK (device_type IN ('COUNTER','SELF_CHECKOUT','UNKNOWN')),
  display_name TEXT,
  is_known     BOOLEAN NOT NULL DEFAULT TRUE,
  PRIMARY KEY (store_id, device_id)
);

CREATE TABLE staff (
  store_id  TEXT NOT NULL REFERENCES stores,
  staff_id  TEXT NOT NULL,
  name      TEXT NOT NULL,
  role      TEXT,
  is_known  BOOLEAN NOT NULL DEFAULT TRUE,
  PRIMARY KEY (store_id, staff_id)
);

CREATE TABLE tax_groups (
  code TEXT PRIMARY KEY, rate_percent NUMERIC(5,2) NOT NULL, description TEXT
);

CREATE TABLE departments (
  code              TEXT PRIMARY KEY,           -- normalised, no zero padding ("10")
  name              TEXT NOT NULL,
  default_tax_group TEXT REFERENCES tax_groups,
  min_age           INT NOT NULL DEFAULT 0,
  is_known          BOOLEAN NOT NULL DEFAULT TRUE
);

-- Prices are per store (two items differ between stores).
CREATE TABLE items (
  store_id    TEXT NOT NULL REFERENCES stores,
  code        TEXT NOT NULL,
  variant     TEXT NOT NULL,
  description TEXT NOT NULL,
  dept_code   TEXT NOT NULL,
  price       NUMERIC(12,2) NOT NULL,
  tax_group   TEXT NOT NULL,
  min_age     INT NOT NULL DEFAULT 0,
  unit        TEXT NOT NULL DEFAULT 'EA',
  containers  INT NOT NULL DEFAULT 0,
  active      BOOLEAN NOT NULL DEFAULT TRUE,
  updated_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (store_id, code, variant)
);

CREATE TABLE business_accounts (
  account_id TEXT PRIMARY KEY, business_name TEXT, home_store TEXT,
  credit_limit NUMERIC(12,2), terms TEXT, status TEXT, is_known BOOLEAN NOT NULL DEFAULT TRUE
);

-- ---------------------------------------------------------------- imports
CREATE TABLE import_files (
  id             BIGSERIAL PRIMARY KEY,
  file_name      TEXT NOT NULL,
  file_kind      TEXT NOT NULL,                 -- TLOG SHIFT EOD PRICELIST ACK REJ
  format_version TEXT,                          -- v2 / v3
  sha256         TEXT NOT NULL,
  size_bytes     BIGINT NOT NULL,
  store_id       TEXT,
  business_date  DATE,
  batch_seq      INT,
  hub_created_at TIMESTAMPTZ,
  status         TEXT NOT NULL CHECK (status IN ('LOADED','DUPLICATE_FILE','PARTIAL','QUARANTINED')),
  reason         TEXT,
  rows_accepted  INT NOT NULL DEFAULT 0,
  rows_duplicate INT NOT NULL DEFAULT 0,
  rows_flagged   INT NOT NULL DEFAULT 0,
  rows_rejected  INT NOT NULL DEFAULT 0,
  imported_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
-- A file is imported once per content; the same content under a new name is a duplicate file.
CREATE UNIQUE INDEX import_files_sha_loaded ON import_files (sha256) WHERE status IN ('LOADED','PARTIAL','QUARANTINED');
CREATE INDEX import_files_name ON import_files (file_name);

CREATE TABLE quarantine (
  id             BIGSERIAL PRIMARY KEY,
  import_file_id BIGINT REFERENCES import_files,
  file_name      TEXT NOT NULL,
  sha256         TEXT NOT NULL,
  scope          TEXT NOT NULL DEFAULT 'FILE',  -- FILE or RECORD
  record_ref     TEXT,                          -- e.g. seq 102520
  reason         TEXT NOT NULL,
  detected_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE import_flags (
  id             BIGSERIAL PRIMARY KEY,
  import_file_id BIGINT REFERENCES import_files,
  store_id       TEXT,
  txn_seq        BIGINT,
  kind           TEXT NOT NULL,                 -- UNKNOWN_DEVICE UNKNOWN_DEPT UNKNOWN_ITEM ...
  severity       TEXT NOT NULL DEFAULT 'WARN',
  detail         TEXT,
  resolved       BOOLEAN NOT NULL DEFAULT FALSE,
  created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX import_flags_txn ON import_flags (store_id, txn_seq);

-- ----------------------------------------------------------- transactions
CREATE TABLE transactions (
  store_id        TEXT NOT NULL REFERENCES stores,
  seq             BIGINT NOT NULL,
  business_date   DATE NOT NULL,
  txn_type        TEXT NOT NULL CHECK (txn_type IN ('SALE','REFUND','NO_SALE','CASH_DROP')),
  status          TEXT NOT NULL CHECK (status IN ('COMPLETED','CANCELLED')),
  device_id       TEXT NOT NULL,
  staff_id        TEXT NOT NULL,
  shift_no        INT NOT NULL,
  started_local   TIMESTAMP NOT NULL,           -- store-local wall clock
  ended_local     TIMESTAMP,
  original_seq    BIGINT,                       -- not a hard FK: may point at nothing
  net             NUMERIC(12,2) NOT NULL DEFAULT 0,
  tax             NUMERIC(12,2) NOT NULL DEFAULT 0,
  gift_card_loads NUMERIC(12,2) NOT NULL DEFAULT 0,
  grand_total     NUMERIC(12,2) NOT NULL DEFAULT 0,
  channel         TEXT NOT NULL CHECK (channel IN ('COUNTER','SELF_CHECKOUT','UNKNOWN')),
  source_file_id  BIGINT REFERENCES import_files,
  source_format   TEXT,
  content_hash    TEXT NOT NULL,
  is_flagged      BOOLEAN NOT NULL DEFAULT FALSE,
  PRIMARY KEY (store_id, seq)
);
CREATE INDEX txn_day ON transactions (store_id, business_date);
CREATE INDEX txn_staff ON transactions (store_id, staff_id);

CREATE TABLE transaction_lines (
  store_id    TEXT NOT NULL,
  seq         BIGINT NOT NULL,
  line_no     INT NOT NULL,
  item_code   TEXT,                              -- NULL for keyed open-department lines
  variant     TEXT,
  description TEXT,
  dept_code   TEXT NOT NULL,
  qty         NUMERIC(10,3) NOT NULL,
  unit_price  NUMERIC(12,2) NOT NULL,
  amount      NUMERIC(12,2) NOT NULL,
  tax_group   TEXT,
  is_void     BOOLEAN NOT NULL DEFAULT FALSE,
  flag        TEXT,
  PRIMARY KEY (store_id, seq, line_no),
  FOREIGN KEY (store_id, seq) REFERENCES transactions ON DELETE CASCADE
);
CREATE INDEX lines_dept ON transaction_lines (dept_code);

CREATE TABLE transaction_taxes (
  store_id TEXT NOT NULL, seq BIGINT NOT NULL, tax_group TEXT NOT NULL,
  taxable NUMERIC(12,2) NOT NULL, tax NUMERIC(12,2) NOT NULL,
  PRIMARY KEY (store_id, seq, tax_group),
  FOREIGN KEY (store_id, seq) REFERENCES transactions ON DELETE CASCADE
);

CREATE TABLE tenders (
  store_id TEXT NOT NULL, seq BIGINT NOT NULL, tender_no INT NOT NULL,
  tender_type TEXT NOT NULL,                     -- CASH CARD MOBILE GIFT ACCOUNT (open set)
  amount NUMERIC(12,2) NOT NULL,
  tendered NUMERIC(12,2), change_given NUMERIC(12,2),
  card_type TEXT, last4 TEXT, auth TEXT, wallet TEXT, gift_card_last4 TEXT, account_id TEXT,
  PRIMARY KEY (store_id, seq, tender_no),
  FOREIGN KEY (store_id, seq) REFERENCES transactions ON DELETE CASCADE
);

-- Events for the watch list: voided lines, cancelled sales, refunds, no-sales, drops.
CREATE TABLE events (
  id BIGSERIAL PRIMARY KEY,
  store_id TEXT NOT NULL, seq BIGINT NOT NULL, line_no INT,
  event_type TEXT NOT NULL CHECK (event_type IN ('VOID_LINE','CANCELLED','REFUND','NO_SALE','CASH_DROP','CASH_DROP_CANCELLED')),
  business_date DATE NOT NULL,
  occurred_local TIMESTAMP NOT NULL,
  device_id TEXT, staff_id TEXT,
  amount NUMERIC(12,2) NOT NULL DEFAULT 0,
  detail TEXT,
  FOREIGN KEY (store_id, seq) REFERENCES transactions ON DELETE CASCADE
);
CREATE INDEX events_day ON events (store_id, business_date, occurred_local DESC);
CREATE INDEX events_type ON events (event_type);

CREATE TABLE cash_drops (
  store_id TEXT NOT NULL, seq BIGINT NOT NULL, envelope_no TEXT,
  amount NUMERIC(12,2) NOT NULL, status TEXT NOT NULL CHECK (status IN ('OK','CANCELLED')),
  PRIMARY KEY (store_id, seq),
  FOREIGN KEY (store_id, seq) REFERENCES transactions ON DELETE CASCADE
);

CREATE TABLE gift_card_activity (
  store_id TEXT NOT NULL, seq BIGINT NOT NULL, line_no INT NOT NULL,
  action TEXT NOT NULL CHECK (action IN ('LOAD','REDEEM')),
  card_last4 TEXT, amount NUMERIC(12,2) NOT NULL,
  PRIMARY KEY (store_id, seq, line_no, action),
  FOREIGN KEY (store_id, seq) REFERENCES transactions ON DELETE CASCADE
);

CREATE TABLE account_charges (
  store_id TEXT NOT NULL, seq BIGINT NOT NULL, account_id TEXT NOT NULL,
  amount NUMERIC(12,2) NOT NULL, business_date DATE NOT NULL,
  source TEXT NOT NULL CHECK (source IN ('TENDER','SUMMARY')),
  PRIMARY KEY (store_id, seq, account_id, source)
);

-- --------------------------------------------------------------- summaries
-- One row per hub summary file as reported. Child tables hold the reported lines.
CREATE TABLE summaries (
  id BIGSERIAL PRIMARY KEY,
  kind TEXT NOT NULL CHECK (kind IN ('SHIFT','EOD')),
  store_id TEXT NOT NULL, business_date DATE NOT NULL, shift_no INT NOT NULL DEFAULT 0,
  closed_local TIMESTAMP,
  transactions INT, net_sales NUMERIC(12,2), tax NUMERIC(12,2),
  gift_card_loads NUMERIC(12,2), grand_total NUMERIC(12,2),
  gift_load_count INT, drop_count INT, drop_amount NUMERIC(12,2), drops_cancelled INT,
  line_voids INT, line_void_amount NUMERIC(12,2),
  cancelled_txns INT, cancelled_amount NUMERIC(12,2),
  refunds INT, refund_amount NUMERIC(12,2), no_sales INT,
  opening_float NUMERIC(12,2), counted_cash NUMERIC(12,2),
  source_file_id BIGINT REFERENCES import_files,
  UNIQUE (kind, store_id, business_date, shift_no)
);
CREATE TABLE summary_tenders (
  summary_id BIGINT NOT NULL REFERENCES summaries ON DELETE CASCADE,
  tender_type TEXT NOT NULL, cnt INT NOT NULL, amount NUMERIC(12,2) NOT NULL,
  PRIMARY KEY (summary_id, tender_type)
);
CREATE TABLE summary_departments (
  summary_id BIGINT NOT NULL REFERENCES summaries ON DELETE CASCADE,
  dept_code TEXT NOT NULL, name TEXT, qty NUMERIC(10,3) NOT NULL, amount NUMERIC(12,2) NOT NULL,
  PRIMARY KEY (summary_id, dept_code)
);
CREATE TABLE summary_taxes (
  summary_id BIGINT NOT NULL REFERENCES summaries ON DELETE CASCADE,
  tax_group TEXT NOT NULL, taxable NUMERIC(12,2) NOT NULL, tax NUMERIC(12,2) NOT NULL,
  PRIMARY KEY (summary_id, tax_group)
);
CREATE TABLE summary_account_charges (
  summary_id BIGINT NOT NULL REFERENCES summaries ON DELETE CASCADE,
  account_id TEXT NOT NULL, seq BIGINT NOT NULL, amount NUMERIC(12,2) NOT NULL,
  PRIMARY KEY (summary_id, account_id, seq)
);

-- ------------------------------------------------- price changes (module 4)
CREATE TABLE change_requests (
  id BIGSERIAL PRIMARY KEY,
  change_id TEXT NOT NULL, store_id TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'DRAFT' CHECK (status IN ('DRAFT','PENDING','APPLIED','PARTIAL','REJECTED')),
  note TEXT, supersedes_id BIGINT REFERENCES change_requests,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(), sent_at TIMESTAMPTZ, resolved_at TIMESTAMPTZ,
  file_name TEXT, reason TEXT,
  UNIQUE (store_id, change_id)
);
CREATE TABLE change_items (
  id BIGSERIAL PRIMARY KEY,
  request_id BIGINT NOT NULL REFERENCES change_requests ON DELETE CASCADE,
  action TEXT NOT NULL CHECK (action IN ('update','add','deactivate')),
  code TEXT NOT NULL, variant TEXT NOT NULL DEFAULT '000',
  old_price NUMERIC(12,2), new_price NUMERIC(12,2),
  description TEXT, dept_code TEXT, tax_group TEXT, min_age INT, unit TEXT, containers INT,
  status TEXT NOT NULL DEFAULT 'PENDING' CHECK (status IN ('PENDING','APPLIED','REJECTED')),
  error_code TEXT, message TEXT
);

-- ----------------------------------------------- purchases (module 5A)
CREATE TABLE purchases (
  id BIGSERIAL PRIMARY KEY,
  store_id TEXT NOT NULL, supplier TEXT NOT NULL, invoice_no TEXT NOT NULL, invoice_date DATE,
  subtotal NUMERIC(12,2), fees NUMERIC(12,2) NOT NULL DEFAULT 0, discounts NUMERIC(12,2) NOT NULL DEFAULT 0,
  total NUMERIC(12,2) NOT NULL, source_file TEXT, validation JSONB, created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (supplier, invoice_no)
);
CREATE TABLE purchase_lines (
  id BIGSERIAL PRIMARY KEY, purchase_id BIGINT NOT NULL REFERENCES purchases ON DELETE CASCADE,
  line_no INT NOT NULL, item_code TEXT, variant TEXT, description TEXT,
  cases NUMERIC(10,3), units_per_case NUMERIC(10,3), case_cost NUMERIC(12,4), line_total NUMERIC(12,2),
  unit_cost NUMERIC(12,4), match_confidence NUMERIC(4,3), is_new_item BOOLEAN NOT NULL DEFAULT FALSE
);

