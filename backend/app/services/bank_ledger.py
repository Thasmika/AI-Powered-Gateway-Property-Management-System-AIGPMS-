"""
Bank ledger — works out bank balances from the source records.

Nothing here is stored as a running balance: vouchers and cheques can be edited,
back-dated or deleted, so every balance is calculated from the opening balance
plus the recorded movements each time it is asked for.

Money out : approved payment vouchers, cleared issued PDCs that have no voucher,
            returned (previously cleared) tenant cheques, bank charges, manual entries
Money in  : cleared tenant cheques, posted bank-transfer receipts, manual entries

Expenses are never counted themselves — their payment vouchers are.
"""
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Dict, List, Optional

from sqlalchemy.orm import Session

from app.models.finance import BankTransaction, Expense
from app.models.loans import PaymentVoucher
from app.models.pdc import (
    BankAccount, ChequeReturn, PDCIssued, PDCReceived, RentalReceipt, RentalReceiptPaymentLine,
)

ZERO = Decimal("0")


@dataclass
class LedgerEntry:
    entry_date: date
    recorded_at: datetime
    source: str                 # payment_voucher | pdc_received | pdc_issued | rental_receipt | cheque_return | manual
    source_id: str
    reference: str
    entry_type: str
    details: str
    amount: Decimal             # positive = money in, negative = money out
    balance_before: Optional[Decimal] = None
    balance_after: Optional[Decimal] = None

    def as_dict(self) -> dict:
        return {
            "date": self.entry_date, "source": self.source, "source_id": self.source_id,
            "reference": self.reference, "type": self.entry_type, "details": self.details,
            "money_in": self.amount if self.amount > 0 else ZERO,
            "money_out": -self.amount if self.amount < 0 else ZERO,
            "balance_before": self.balance_before, "balance_after": self.balance_after,
        }


def business_today() -> date:
    """Today in the UAE (UTC+4); the server clock runs on UTC."""
    return (datetime.utcnow() + timedelta(hours=4)).date()


def match_account_id(accounts: List[BankAccount], deposit_text: Optional[str]) -> Optional[str]:
    """Resolve 'name, number, IBAN, bank' (how deposits were saved) to an account by its number."""
    parts = {p.strip() for p in (deposit_text or "").split(",") if p.strip()}
    found = [a.account_id for a in accounts if a.account_number.strip() in parts]
    return found[0] if len(found) == 1 else None


def _collect(db: Session) -> Dict[str, List[LedgerEntry]]:
    entries: Dict[str, List[LedgerEntry]] = defaultdict(list)

    def add(account_id, on, recorded_at, source, source_id, reference, entry_type, details, amount):
        if account_id and amount:
            recorded_at = recorded_at or datetime.combine(on, datetime.min.time())
            entries[account_id].append(LedgerEntry(
                on, recorded_at, source, source_id, reference, entry_type, details or "", Decimal(amount)))

    # ── Payment vouchers ──
    vouchers = db.query(PaymentVoucher).filter(
        PaymentVoucher.bank_account_id.isnot(None), PaymentVoucher.approval_status == "Approved").all()
    for v in vouchers:
        details = " — ".join(x for x in (v.payee_name, v.purpose) if x)
        add(v.bank_account_id, v.created_at.date(), v.created_at, "payment_voucher", v.voucher_id,
            v.voucher_number, "Payment Voucher", details, -v.amount)

    # ── Issued PDCs: the voucher already deducted the money when there is one ──
    voucher_ids = {v.voucher_id for v in vouchers}
    expenses_with_voucher = {v.expense_id for v in vouchers if v.expense_id}
    covered_pdcs = {
        pdc_id for pdc_id, expense_id in
        db.query(Expense.pdc_issued_id, Expense.expense_id).filter(Expense.pdc_issued_id.isnot(None))
        if expense_id in expenses_with_voucher
    }
    for p in db.query(PDCIssued).filter(PDCIssued.status == "Cleared", PDCIssued.cleared_at.isnot(None)):
        if p.related_payment_voucher_id in voucher_ids or p.pdc_issued_id in covered_pdcs:
            continue
        add(p.bank_account_id, p.cleared_at.date(), p.cleared_at, "pdc_issued", p.pdc_issued_id,
            p.pdc_issue_reference, "Cheque Issued", f"{p.payee_name} — cheque {p.cheque_number}", -p.cheque_amount)

    # ── Tenant cheques: money is in the bank once cleared ──
    deposited = {
        p.pdc_received_id: p for p in
        db.query(PDCReceived).filter(PDCReceived.deposit_bank_account_id.isnot(None), PDCReceived.status != "Cancelled")
    }
    for p in deposited.values():
        if p.cleared_at:
            add(p.deposit_bank_account_id, p.cleared_at.date(), p.cleared_at, "pdc_received", p.pdc_received_id,
                p.pdc_receipt_reference, "Cheque Cleared",
                f"{p.account_holder or p.bank_name} — cheque {p.cheque_number}", p.cheque_amount)
    for r in db.query(ChequeReturn):
        p = deposited.get(r.pdc_received_id)
        if not p:
            continue
        if p.cleared_at:
            add(p.deposit_bank_account_id, r.return_date, r.created_at, "cheque_return", r.return_id,
                p.pdc_receipt_reference, "Cheque Returned",
                f"Cheque {p.cheque_number} returned — {r.return_reason or ''}", -p.cheque_amount)
        add(p.deposit_bank_account_id, r.return_date, r.created_at, "cheque_return", r.return_id,
            p.pdc_receipt_reference, "Bank Charge", f"Charge for returned cheque {p.cheque_number}",
            -(r.bank_charges or ZERO))

    # ── Tenant bank transfers ──
    for line, receipt in db.query(RentalReceiptPaymentLine, RentalReceipt).join(
        RentalReceipt, RentalReceipt.receipt_id == RentalReceiptPaymentLine.receipt_id
    ).filter(
        RentalReceiptPaymentLine.instrument_type == "Bank Transfer",
        RentalReceiptPaymentLine.line_status == "Active",
        RentalReceiptPaymentLine.bank_account_id.isnot(None),
        RentalReceipt.receipt_status == "Posted",
    ):
        add(line.bank_account_id, line.instrument_date or receipt.receipt_date, receipt.posted_at, "rental_receipt",
            receipt.receipt_id, receipt.receipt_number, "Bank Transfer In",
            receipt.payment_purpose or "Rental receipt", line.amount)

    # ── Manual entries (cash deposits, withdrawals, transfers, charges) ──
    for t in db.query(BankTransaction):
        money_in = t.transaction_type == "Deposit"
        add(t.bank_account_id, t.transaction_date, t.created_at, "manual", t.transaction_id, t.reference or "—",
            "Transfer Out" if t.transaction_type == "Transfer" else t.transaction_type,
            t.description, t.amount if money_in else -t.amount)
        if t.transaction_type == "Transfer":
            add(t.to_account_id, t.transaction_date, t.created_at, "manual", t.transaction_id, t.reference or "—",
                "Transfer In", t.description, t.amount)
    return entries


def build_ledgers(db: Session) -> Dict[str, List[LedgerEntry]]:
    """
    Every account's entries in date order with the balance before and after each one.

    An account without an opening balance keeps its entries but has no balances: a figure
    starting from zero would look real and be wrong. The opening balance is the amount at the
    START of its date, so entries dated earlier are already included in it and are left out.
    """
    raw = _collect(db)
    today = business_today()
    ledgers: Dict[str, List[LedgerEntry]] = {}
    for account in db.query(BankAccount).all():
        rows = sorted((e for e in raw.get(account.account_id, []) if e.entry_date <= today),
                      key=lambda e: (e.entry_date, e.recorded_at))
        if account.opening_balance is not None:
            if account.opening_balance_date:
                rows = [e for e in rows if e.entry_date >= account.opening_balance_date]
            running = Decimal(account.opening_balance)
            for e in rows:
                e.balance_before = running
                running += e.amount
                e.balance_after = running
        ledgers[account.account_id] = rows
    return ledgers


def current_balance(account: BankAccount, rows: List[LedgerEntry]) -> Optional[Decimal]:
    if account.opening_balance is None:
        return None
    return rows[-1].balance_after if rows else Decimal(account.opening_balance)
