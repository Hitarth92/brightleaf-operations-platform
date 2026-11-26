"""Development helper: wipe imported data (keeps schema and master data)."""
from . import db

def reset_imported():
    with db.tx() as c:
        c.execute("""TRUNCATE hub_change_results, summary_account_charges, summary_taxes, summary_departments, summary_tenders, summaries,
                     account_charges, gift_card_activity, cash_drops, events, tenders, transaction_taxes, transaction_lines, transactions,
                     import_flags, quarantine, import_files, items, departments, tax_groups RESTART IDENTITY CASCADE""")
        c.execute("DELETE FROM devices WHERE NOT is_known")
        c.execute("DELETE FROM staff WHERE NOT is_known")

if __name__ == "__main__":
    reset_imported(); print("reset")
