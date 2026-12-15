"""
Bank Ledger API — bank balances before and after every payment.

Balances are restricted to finance roles, so they are served here and deliberately
not added to the bank-account or voucher responses that any logged-in user can read.
"""
from datetime import date, datetime
from decimal import Decimal
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.api.deps import require_roles
from app.database.session import get_db
from app.models.auth import User
from app.models.finance import BankTransaction
from app.models.pdc import BankAccount, PDCReceived
from app.schemas.bank_ledger import BankTransactionCreate, OpeningBalanceUpdate
from app.services.bank_ledger import ZERO, build_ledgers, business_today, current_balance

router = APIRouter()
finance_only = require_roles(["Accountant", "Managing Director", "Administrator"])


def _get_account(db: Session, account_id: str) -> BankAccount:
    account = db.query(BankAccount).filter(BankAccount.account_id == account_id).first()
    if not account:
        raise HTTPException(status_code=404, detail="Bank account not found")
    return account


def _account_summary(account: BankAccount, rows: list, uncleared: Decimal) -> dict:
    return {
        "account_id": account.account_id, "account_name": account.account_name, "bank_name": account.bank_name,
        "account_number": account.account_number, "currency": account.currency, "status": account.status,
        "opening_balance": account.opening_balance, "opening_balance_date": account.opening_balance_date,
        "money_in": sum((e.amount for e in rows if e.amount > 0), ZERO),
        "money_out": -sum((e.amount for e in rows if e.amount < 0), ZERO),
        "current_balance": current_balance(account, rows),
        "uncleared_deposits": uncleared,
    }


def _uncleared(db: Session) -> dict:
    return dict(db.query(PDCReceived.deposit_bank_account_id, func.sum(PDCReceived.cheque_amount)).filter(
        PDCReceived.status == "Deposited", PDCReceived.deposit_bank_account_id.isnot(None)
    ).group_by(PDCReceived.deposit_bank_account_id).all())


@router.get("/balances")
def list_balances(db: Session = Depends(get_db), current_user: User = Depends(finance_only)):
    ledgers, uncleared = build_ledgers(db), _uncleared(db)
    accounts = db.query(BankAccount).order_by(BankAccount.bank_name, BankAccount.account_name).all()
    return [_account_summary(a, ledgers[a.account_id], uncleared.get(a.account_id) or ZERO)
            for a in accounts if a.status == "Active"]


@router.get("/voucher-balances")
def voucher_balances(db: Session = Depends(get_db), current_user: User = Depends(finance_only)):
    """{voucher_id: {before, after}} — vouchers with no known bank balance are left out."""
    return {
        e.source_id: {"before": e.balance_before, "after": e.balance_after}
        for rows in build_ledgers(db).values() for e in rows
        if e.source == "payment_voucher" and e.balance_before is not None
    }


@router.get("/accounts/{account_id}/statement")
def statement(
    account_id: str, date_from: Optional[date] = None, date_to: Optional[date] = None,
    db: Session = Depends(get_db), current_user: User = Depends(finance_only),
):
    account = _get_account(db, account_id)
    rows = build_ledgers(db)[account_id]
    shown = [e for e in rows if (not date_from or e.entry_date >= date_from) and (not date_to or e.entry_date <= date_to)]
    return {
        "account": _account_summary(account, rows, _uncleared(db).get(account_id) or ZERO),
        "entries": [e.as_dict() for e in shown],
    }


@router.put("/accounts/{account_id}/opening-balance")
def set_opening_balance(
    account_id: str, data: OpeningBalanceUpdate,
    db: Session = Depends(get_db), current_user: User = Depends(finance_only),
):
    account = _get_account(db, account_id)
    if data.opening_balance_date > business_today():
        raise HTTPException(status_code=400, detail="Opening balance date cannot be in the future")
    account.opening_balance = data.opening_balance
    account.opening_balance_date = data.opening_balance_date
    db.commit()
    return _account_summary(account, build_ledgers(db)[account_id], _uncleared(db).get(account_id) or ZERO)


@router.post("/transactions", status_code=201)
def create_transaction(
    data: BankTransactionCreate, db: Session = Depends(get_db), current_user: User = Depends(finance_only),
):
    account = _get_account(db, data.bank_account_id)
    if data.transaction_type == "Transfer":
        if not data.to_account_id or data.to_account_id == data.bank_account_id:
            raise HTTPException(status_code=400, detail="Select a different account to transfer to")
        if _get_account(db, data.to_account_id).currency != account.currency:
            raise HTTPException(status_code=400, detail="Transfers must be between accounts of the same currency")
    elif data.to_account_id:
        raise HTTPException(status_code=400, detail="Only transfers have a destination account")
    if data.transaction_date > business_today():
        raise HTTPException(status_code=400, detail="Transaction date cannot be in the future")
    txn = BankTransaction(**data.model_dump(), created_by=current_user.user_id, created_at=datetime.utcnow())
    db.add(txn)
    db.commit()
    return {"transaction_id": txn.transaction_id}


@router.delete("/transactions/{transaction_id}", status_code=204)
def delete_transaction(
    transaction_id: str, db: Session = Depends(get_db), current_user: User = Depends(finance_only),
):
    txn = db.query(BankTransaction).filter(BankTransaction.transaction_id == transaction_id).first()
    if not txn:
        raise HTTPException(status_code=404, detail="Bank transaction not found")
    db.delete(txn)
    db.commit()
