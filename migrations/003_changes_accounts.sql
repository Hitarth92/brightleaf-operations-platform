ALTER TABLE change_requests DROP CONSTRAINT change_requests_status_check;
ALTER TABLE change_requests ADD CONSTRAINT change_requests_status_check
  CHECK (status IN ('DRAFT','SENDING','PENDING','APPLIED','PARTIAL','REJECTED'));
ALTER TABLE change_items ADD COLUMN old_description TEXT;
ALTER TABLE change_items ADD COLUMN applied_locally BOOLEAN NOT NULL DEFAULT FALSE;

-- Payments received from business accounts. The hub does not accept account maintenance (E410), so
-- this ledger lives only in the platform and is never written to the inbox.
CREATE TABLE account_payments (
  id BIGSERIAL PRIMARY KEY,
  account_id TEXT NOT NULL REFERENCES business_accounts,
  paid_on DATE NOT NULL,
  amount NUMERIC(12,2) NOT NULL CHECK (amount > 0),
  reference TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
