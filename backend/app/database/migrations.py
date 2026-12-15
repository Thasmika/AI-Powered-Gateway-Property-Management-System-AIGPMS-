"""
Lightweight, idempotent startup migrations.

create_all() only creates missing tables — it never adds columns to existing
ones. These helpers add new columns (SQLite and PostgreSQL) and backfill data.
"""
import logging
import uuid
from datetime import datetime

from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine

log = logging.getLogger(__name__)


def _add_column_if_missing(engine: Engine, table: str, column: str, col_type: str) -> None:
    cols = {c["name"] for c in inspect(engine).get_columns(table)}
    if column not in cols:
        try:
            with engine.begin() as conn:
                conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {col_type}"))
            log.info("Added column %s.%s", table, column)
        except Exception as e:
            # Several gunicorn workers start at once; another may have added it first.
            if "duplicate column" not in str(e).lower() and "already exists" not in str(e).lower():
                raise


def migrate_payment_voucher_links(engine: Engine) -> None:
    """Add payee_id / bank_account_id to payment_vouchers and link legacy payees."""
    _add_column_if_missing(engine, "payment_vouchers", "payee_id", "VARCHAR(36)")
    _add_column_if_missing(engine, "payment_vouchers", "bank_account_id", "VARCHAR(36)")

    # Backfill: link vouchers that only have a typed payee_name to a supplier record,
    # creating the supplier when no active one with that name exists.
    with engine.begin() as conn:
        rows = conn.execute(text(
            "SELECT voucher_id, payee_name, payee_type FROM payment_vouchers "
            "WHERE payee_id IS NULL AND payee_name IS NOT NULL AND TRIM(payee_name) <> ''"
        )).fetchall()
        if not rows:
            return
        suppliers = {
            name.strip().lower(): sid
            for sid, name in conn.execute(text(
                "SELECT supplier_id, supplier_name FROM suppliers WHERE is_active = :t"
            ), {"t": True}).fetchall()
            if name
        }
        now = datetime.utcnow()
        for voucher_id, payee_name, payee_type in rows:
            key = payee_name.strip().lower()
            sid = suppliers.get(key)
            if not sid:
                sid = str(uuid.uuid4())
                conn.execute(text(
                    "INSERT INTO suppliers (supplier_id, supplier_name, supplier_type, is_active, created_date, updated_date) "
                    "VALUES (:id, :name, :type, :t, :now, :now)"
                ), {"id": sid, "name": payee_name.strip(), "type": payee_type, "t": True, "now": now})
                suppliers[key] = sid
            conn.execute(text("UPDATE payment_vouchers SET payee_id = :sid WHERE voucher_id = :vid AND payee_id IS NULL"),
                         {"sid": sid, "vid": voucher_id})
        log.info("Linked %d payment vouchers to payee records", len(rows))


def migrate_expense_voucher_links(engine: Engine) -> None:
    """Index payment_vouchers.expense_id and link legacy vouchers via expenses.payment_voucher_ref."""
    try:
        with engine.begin() as conn:
            conn.execute(text(
                "CREATE INDEX IF NOT EXISTS ix_payment_vouchers_expense_id ON payment_vouchers (expense_id)"
            ))
    except Exception as e:
        if "already exists" not in str(e).lower():
            raise

    # Before vouchers were linked by FK, the voucher number was typed into the expense.
    with engine.begin() as conn:
        rows = conn.execute(text(
            "SELECT e.expense_id, pv.voucher_id FROM expenses e "
            "JOIN payment_vouchers pv ON UPPER(TRIM(pv.voucher_number)) = UPPER(TRIM(e.payment_voucher_ref)) "
            "WHERE pv.expense_id IS NULL AND e.payment_voucher_ref IS NOT NULL AND TRIM(e.payment_voucher_ref) <> ''"
        )).fetchall()
        for expense_id, voucher_id in rows:
            conn.execute(text("UPDATE payment_vouchers SET expense_id = :eid WHERE voucher_id = :vid AND expense_id IS NULL"),
                         {"eid": expense_id, "vid": voucher_id})
        if rows:
            log.info("Linked %d payment vouchers to expenses via payment_voucher_ref", len(rows))


def migrate_bank_ledger(engine: Engine) -> None:
    """Add bank-balance columns and link past cheque deposits to their bank account."""
    _add_column_if_missing(engine, "bank_accounts", "opening_balance", "NUMERIC(16, 2)")
    _add_column_if_missing(engine, "bank_accounts", "opening_balance_date", "DATE")
    _add_column_if_missing(engine, "pdc_received", "deposit_bank_account_id", "VARCHAR(36)")
    _add_column_if_missing(engine, "rental_receipt_payment_lines", "bank_account_id", "VARCHAR(36)")

    # Deposits were saved as "name, number, IBAN, bank" text; the account number identifies the account.
    with engine.begin() as conn:
        rows = conn.execute(text(
            "SELECT pdc_received_id, deposit_bank_account FROM pdc_received "
            "WHERE deposit_bank_account_id IS NULL AND deposit_bank_account IS NOT NULL"
        )).fetchall()
        if not rows:
            return
        accounts = conn.execute(text("SELECT account_id, account_number FROM bank_accounts")).fetchall()
        linked = 0
        for pdc_id, deposit_text in rows:
            parts = {p.strip() for p in deposit_text.split(",")}
            found = [aid for aid, number in accounts if number.strip() in parts]
            if len(found) == 1:
                conn.execute(text("UPDATE pdc_received SET deposit_bank_account_id = :aid WHERE pdc_received_id = :pid"),
                             {"aid": found[0], "pid": pdc_id})
                linked += 1
        log.info("Linked %d of %d cheque deposits to bank accounts", linked, len(rows))


def run_startup_migrations(engine: Engine) -> None:
    # Sign-in depends on this column, so a failure here must stop the start-up.
    _add_column_if_missing(engine, "users", "password_changed_at", "TIMESTAMP")
    try:
        migrate_payment_voucher_links(engine)
    except Exception:  # never block app startup on a migration problem
        log.exception("Payment voucher link migration failed")
    try:
        migrate_expense_voucher_links(engine)
    except Exception:
        log.exception("Expense ↔ payment voucher link migration failed")
    try:
        migrate_bank_ledger(engine)
    except Exception:
        log.exception("Bank ledger migration failed")
