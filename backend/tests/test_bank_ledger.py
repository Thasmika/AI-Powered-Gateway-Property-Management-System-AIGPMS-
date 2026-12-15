"""Bank balances before/after every payment."""
from datetime import date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.deps import get_current_user
from app.database.migrations import migrate_bank_ledger
from app.database.session import Base, get_db
from app.main import app
from app.models.auth import Role, User
from app.models.loans import PaymentVoucher
from app.models.pdc import BankAccount, PDCIssued, PDCReceived, RentalReceipt, RentalReceiptPaymentLine

API = "/api/v1/bank-ledger"
TODAY = date.today()


@pytest.fixture
def env():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    db = Session()
    db.add_all([
        BankAccount(account_id="A", account_name="Main", bank_name="NBD", account_number="111"),
        BankAccount(account_id="B", account_name="Second", bank_name="RAK", account_number="222"),
    ])
    db.commit()

    def use_db():
        s = Session()
        try:
            yield s
        finally:
            s.close()

    saved = dict(app.dependency_overrides)
    app.dependency_overrides[get_db] = use_db
    login = lambda role: app.dependency_overrides.__setitem__(
        get_current_user, lambda: User(user_id="u1", status="Active", role=Role(role_name=role)))
    login("Accountant")
    yield type("Env", (), {"c": TestClient(app), "db": db, "login": staticmethod(login), "engine": engine})
    app.dependency_overrides.clear()
    app.dependency_overrides.update(saved)
    db.close()


def open_with(env, account="A", amount=50000, days_ago=10):
    r = env.c.put(f"{API}/accounts/{account}/opening-balance", json={
        "opening_balance": amount, "opening_balance_date": str(TODAY - timedelta(days=days_ago))})
    assert r.status_code == 200, r.text


def voucher(env, number, amount, days_ago=0, **kw):
    v = PaymentVoucher(**{**dict(voucher_id=number, voucher_number=number, payee_name="P", amount=amount, bank_account_id="A",
                       approval_status="Approved", created_at=datetime.utcnow() - timedelta(days=days_ago)), **kw})
    env.db.add(v); env.db.commit()
    return v


def tenant_cheque(env, ref, amount, **kw):
    p = PDCReceived(**{**dict(pdc_received_id=ref, pdc_receipt_reference=ref, property_id="p", tenant_id="t", lease_id="l",
                    lease_version_id="v", cheque_number=ref, bank_name="X", cheque_date=TODAY, cheque_amount=amount,
                    date_received=TODAY, deposit_bank_account_id="A", status="Deposited"), **kw})
    env.db.add(p); env.db.commit()
    return p


def balance(env, account="A"):
    return next(a for a in env.c.get(f"{API}/balances").json() if a["account_id"] == account)["current_balance"]


def vb(env):
    return env.c.get(f"{API}/voucher-balances").json()


def test_before_and_after_each_payment(env):
    open_with(env)
    voucher(env, "PV1", 5810, days_ago=2)
    voucher(env, "PV2", 1000.50, days_ago=1)
    assert vb(env) == {"PV1": {"before": 50000, "after": 44190}, "PV2": {"before": 44190, "after": 43189.5}}
    assert balance(env) == 43189.5


def test_edit_and_delete_update_later_balances(env):
    open_with(env)
    first = voucher(env, "PV1", 5000, days_ago=2)
    voucher(env, "PV2", 1000, days_ago=1)
    first.amount = 2000; env.db.commit()
    assert vb(env)["PV2"] == {"before": 48000, "after": 47000}
    env.db.delete(first); env.db.commit()
    assert vb(env)["PV2"] == {"before": 50000, "after": 49000}


def test_voucher_created_through_api_updates_balance(env):
    open_with(env)
    r = env.c.post("/api/v1/loans/payment-vouchers", json={
        "payee_name": "P", "amount": 5810, "bank_account_id": "A", "payment_method": "Cheque"})
    assert r.status_code == 201, r.text
    assert vb(env)[r.json()["voucher_id"]] == {"before": 50000, "after": 44190}


def test_no_opening_balance_means_no_balance(env):
    voucher(env, "PV1", 100)
    assert balance(env) is None
    assert vb(env) == {}


def test_payments_before_opening_date_and_unapproved_are_ignored(env):
    open_with(env, days_ago=3)
    voucher(env, "OLD", 100, days_ago=5)
    voucher(env, "REJ", 100, approval_status="Rejected")
    voucher(env, "CASH", 100, bank_account_id=None)
    assert balance(env) == 50000 and vb(env) == {}


def test_cheque_counts_only_once_cleared_through_api(env):
    open_with(env)
    tenant_cheque(env, "C1", 7000, status="Received", deposit_bank_account_id=None)
    r = env.c.post("/api/v1/pdc-received/C1/deposit", json={"deposit_bank_account": "Main, 111, N/A, NBD"})
    assert r.status_code == 200, r.text
    assert balance(env) == 50000
    assert env.c.post("/api/v1/pdc-received/C1/clear", json={}).status_code == 200
    assert balance(env) == 57000
    r = env.c.post("/api/v1/pdc-received/C1/return", json={
        "return_date": str(datetime.utcnow().date()), "return_reason": "Funds", "bank_charges": 50})
    assert r.status_code == 200, r.text
    assert balance(env) == 49950


def test_issued_cheque_with_voucher_is_not_deducted_twice(env):
    open_with(env)
    voucher(env, "PV1", 1000, days_ago=1)
    common = dict(payee_name="P", cheque_number="1", bank_account_id="A", cheque_date=TODAY, cheque_amount=1000,
                  status="Cleared", cleared_at=datetime.utcnow())
    env.db.add(PDCIssued(pdc_issue_reference="I1", related_payment_voucher_id="PV1", **common)); env.db.commit()
    assert balance(env) == 49000
    env.db.add(PDCIssued(pdc_issue_reference="I2", **common)); env.db.commit()
    assert balance(env) == 48000


def test_posted_bank_transfer_receipt_is_added(env):
    open_with(env)
    r = RentalReceipt(receipt_id="R", receipt_number="R", receipt_date=TODAY, tenant_id="t", property_id="p", lease_id="l",
                      lease_version_id="v", total_amount=500, receipt_status="Draft")
    env.db.add_all([r, RentalReceiptPaymentLine(receipt_id="R", line_number=1, instrument_type="Bank Transfer",
                                                amount=500, bank_account_id="A")])
    env.db.commit()
    assert balance(env) == 50000
    r.receipt_status, r.posted_at = "Posted", datetime.utcnow(); env.db.commit()
    assert balance(env) == 50500


def test_manual_transactions(env):
    open_with(env); open_with(env, "B", 100)
    post = lambda **kw: env.c.post(f"{API}/transactions", json={
        "bank_account_id": "A", "transaction_date": str(TODAY), "amount": 1000, **kw})
    assert post(transaction_type="Deposit").status_code == 201
    transfer = post(transaction_type="Transfer", to_account_id="B")
    assert (balance(env), balance(env, "B")) == (50000, 1100)
    assert post(transaction_type="Transfer").status_code == 400
    assert post(transaction_type="Transfer", to_account_id="A").status_code == 400
    assert post(transaction_type="Deposit", amount=-5).status_code == 422
    assert post(transaction_type="Deposit", transaction_date=str(TODAY + timedelta(days=5))).status_code == 400
    assert env.c.delete(f"{API}/transactions/{transfer.json()['transaction_id']}").status_code == 204
    assert (balance(env), balance(env, "B")) == (51000, 100)


def test_statement_filter_keeps_true_running_balance(env):
    open_with(env)
    voucher(env, "PV1", 1000, days_ago=5)
    voucher(env, "PV2", 2000, days_ago=1)
    e = env.c.get(f"{API}/accounts/A/statement", params={"date_from": str(TODAY - timedelta(days=3))}).json()["entries"]
    assert [(x["reference"], x["balance_before"], x["balance_after"]) for x in e] == [("PV2", 49000, 47000)]


@pytest.mark.parametrize("role,code", [("Administrator", 200), ("Managing Director", 200), ("Camp Supervisor", 403)])
def test_only_finance_roles_see_balances(env, role, code):
    env.login(role)
    for path in ("/balances", "/voucher-balances", "/accounts/A/statement"):
        assert env.c.get(API + path).status_code == code


def test_migration_links_old_deposits_and_is_repeatable(env):
    tenant_cheque(env, "C1", 5, deposit_bank_account_id=None, deposit_bank_account="Second, 222, N/A, RAK")
    tenant_cheque(env, "C2", 5, deposit_bank_account_id=None, deposit_bank_account="unknown")
    migrate_bank_ledger(env.engine); migrate_bank_ledger(env.engine)
    with env.engine.begin() as c:
        assert dict(c.execute(text("select pdc_received_id, deposit_bank_account_id from pdc_received")).fetchall()) == {"C1": "B", "C2": None}
