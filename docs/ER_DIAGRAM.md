# Entity-relationship diagram

Source of truth: `migrations/*.sql`. The diagram is Mermaid, so GitHub and most Markdown viewers render it.
Money columns are `NUMERIC(12,2)`, quantities `NUMERIC(10,3)`. Foreign keys to reference data are deliberately
**absent** on transaction columns (device, staff, department, item): unknown references must load and be flagged, not be rejected.

```mermaid
erDiagram
  stores ||--o{ devices : has
  stores ||--o{ staff : employs
  stores ||--o{ items : "prices per store"
  stores ||--o{ transactions : records
  departments ||--o{ items : classifies
  tax_groups ||--o{ departments : "default tax"

  import_files ||--o{ transactions : "source of"
  import_files ||--o{ quarantine : "damage record"
  import_files ||--o{ import_flags : "raised by"
  import_files ||--o{ summaries : "source of"
  import_files ||--o{ hub_change_results : "source of"

  transactions ||--o{ transaction_lines : contains
  transactions ||--o{ transaction_taxes : "tax per group"
  transactions ||--o{ tenders : "paid by"
  transactions ||--o{ events : "watch list"
  transactions ||--o| cash_drops : "is a"
  transactions ||--o{ gift_card_activity : "loads/redeems"

  business_accounts ||--o{ account_payments : "local ledger"
  business_accounts ||--o{ account_charges : "charged"
  summaries ||--o{ summary_tenders : has
  summaries ||--o{ summary_departments : has
  summaries ||--o{ summary_taxes : has
  summaries ||--o{ summary_account_charges : has

  change_requests ||--o{ change_items : contains
  change_requests ||--o| change_requests : "supersedes (fix and re-send)"
  purchases ||--o{ purchase_lines : contains
  app_users ||--o{ app_sessions : "signed in as"
  invoice_drafts }o--o| purchases : "saved as"

  app_users { text username PK
    text role "owner manager staff"
    text_array stores "store access; owners see all"
    text password_hash "scrypt, salted" }
  app_sessions { text token_hash PK "sha256 of the cookie token"
    text username FK
    timestamptz expires_at }
  transactions { text store_id PK
    bigint seq PK
    date business_date
    text txn_type "SALE REFUND NO_SALE CASH_DROP"
    text status "COMPLETED CANCELLED"
    text device_id "no FK: unknown loads"
    text staff_id "no FK: unknown loads"
    bigint original_seq "no FK: may point at nothing"
    numeric net
    numeric tax
    numeric gift_card_loads
    numeric grand_total
    text content_hash "detects conflicting re-delivery" }
  transaction_lines { text store_id PK
    bigint seq PK
    int line_no PK
    text item_code "NULL for keyed open-department"
    text dept_code
    numeric qty
    numeric amount
    boolean is_void "kept, excluded from sales" }
  import_files { bigint id PK
    text file_name
    text sha256 "unique among loaded files"
    text status "LOADED PARTIAL DUPLICATE_FILE QUARANTINED"
    int rows_accepted
    int rows_duplicate
    int rows_flagged
    int rows_rejected }
  summaries { text kind "SHIFT or EOD"
    text store_id
    date business_date
    int shift_no
    numeric net_sales
    numeric grand_total
    numeric counted_cash }
  change_requests { text change_id "unique per store"
    text store_id
    text status "DRAFT SENDING PENDING APPLIED PARTIAL REJECTED" }
```
