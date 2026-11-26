# How duplicates are detected, and why

Two levels, because the data contains two different kinds of repetition.

## 1. Transaction level (the one that protects the numbers)
**Key: `(store_id, seq)`**, enforced by the primary key of `transactions` and used with `INSERT ... ON CONFLICT DO NOTHING`.

Why this key:
- The spec guarantees `seq` is unique within a store and every event uses one.
- I verified it on the data: 32 `(store, seq)` pairs appear in more than one file and every repeat is identical in content.
- Tempting alternatives fail on this data: the **file name** is not reliable (`TLOG_BL02_000052-1.xml` is a byte-identical copy under a new name),
  `batchSeq` is not a transaction id (the hub may write the same batch twice, and batches 32 and 33 of BL01 overlap by 4 transactions
  with different `batchSeq`), and `device + start time` collides (two different sales on one register in the same second).

If a re-delivered transaction has the **same key but different content**, the first version is kept, the repeat is counted as a duplicate,
and a `DUPLICATE_CONFLICT` flag is raised (detected with `content_hash`). The data contains none, but a real hub could.

## 2. File level (the one that saves work and gives a clean audit trail)
**Key: `(file_name, sha256)`** to skip a file already seen, and a partial unique index on `sha256` to recognise the same content under a new name.
- Same name and same bytes: nothing happens (a poll or restart re-reads it).
- New name, same bytes: recorded as `DUPLICATE_FILE` with the number of duplicate rows, nothing loaded.
- Same name, different bytes (a hub rewrote it): processed again; the transaction key keeps the data correct.

Each file is imported in **one database transaction** that also writes its audit row, so a crash cannot leave a half-loaded file.
Business date always comes from the batch header, never from the file name or time, so a late file lands on the right day.
