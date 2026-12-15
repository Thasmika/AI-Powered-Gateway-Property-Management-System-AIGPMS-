"""Attacks the system must refuse, and the normal work that must keep going."""
import base64
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from jose import jwt
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.endpoints import auth as auth_module
from app.core import permissions as perm
from app.core.config import settings
from app.database.init_db import init_db
from app.database.session import Base, get_db
from app.main import app
from app.models.auth import User
from app.models.ownership import LegalOwner
from app.models.tenant import Tenant

API, PASSWORD = "/api/v1", "Seeded-Test-Pass-1"
EMAIL = {
    perm.MD: "md@aigpms.com", perm.ACCOUNTANT: "accountant@aigpms.com", perm.CAMP: "supervisor@aigpms.com",
    perm.MAINTENANCE: "maintenance@aigpms.com", perm.ADMIN: "admin@aigpms.com", perm.AI_ADMIN: "aiadmin@aigpms.com",
}
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64


@pytest.fixture
def env():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    db = Session()
    init_db(db)

    def use_db():
        s = Session()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_db] = use_db
    yield db
    app.dependency_overrides.pop(get_db, None)
    db.close()


def login(role, password=PASSWORD):
    c = TestClient(app)
    r = c.post(f"{API}/auth/login", json={"email": EMAIL[role], "password": password})
    assert r.status_code == 200, r.text
    c.headers["Authorization"] = f"Bearer {r.json()['access_token']}"
    return c


def user_id(db, role):
    return db.query(User).filter(User.email == EMAIL[role]).first().user_id


def claims(db, **kw):
    now = int(datetime.utcnow().timestamp())
    return {"sub": EMAIL[perm.ADMIN], "role_name": perm.ADMIN, "user_id": user_id(db, perm.ADMIN),
            "iat": now, "exp": now + 10 ** 6, **kw}


def me(token):
    return TestClient(app).get(f"{API}/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code


# ── Tokens ──────────────────────────────────────────────────────────────────

def test_forged_tokens_are_refused(env):
    data = claims(env)
    body = base64.b64encode(json.dumps(data).encode()).decode()
    none = ".".join(base64.urlsafe_b64encode(json.dumps(p).encode()).decode().rstrip("=")
                    for p in ({"alg": "none", "typ": "JWT"}, data)) + "."
    assert me(f"mock.{body}.signature") == 401          # worked before this fix
    assert me(none) == 401
    assert me(jwt.encode(data, "09d25e094faa6ca2556c818166b7a9563b93f7099f6f0f4caa6cf63b88e8d3e7")) == 401
    assert me(jwt.encode(data, settings.SECRET_KEY)) == 200
    assert me(jwt.encode(claims(env, exp=1), settings.SECRET_KEY)) == 401


def test_deactivated_user_is_locked_out_at_once(env):
    c = login(perm.CAMP)
    assert c.get(f"{API}/tenants/").status_code == 200
    env.query(User).filter(User.email == EMAIL[perm.CAMP]).update({"status": "Inactive"}); env.commit()
    assert c.get(f"{API}/tenants/").status_code == 401


@pytest.mark.parametrize("key", ["", "short", "09d25e094faa6ca2556c818166b7a9563b93f7099f6f0f4caa6cf63b88e8d3e7"])
def test_app_refuses_to_start_with_an_unsafe_key(key):
    r = subprocess.run([sys.executable, "-c", "import app.core.config"], env={**os.environ, "SECRET_KEY": key},
                       capture_output=True, text=True)
    assert r.returncode != 0 and "SECRET_KEY" in r.stderr


# ── Passwords ───────────────────────────────────────────────────────────────

def test_password_guessing_is_blocked(env):
    c = TestClient(app)
    bad = {"email": EMAIL[perm.ADMIN], "password": "wrong"}
    assert [c.post(f"{API}/auth/login", json=bad).status_code for _ in range(6)] == [400] * 5 + [429]
    assert c.post(f"{API}/auth/login", json={**bad, "password": PASSWORD}).status_code == 429
    login(perm.MD)  # other people are not affected
    env.query(auth_module.LoginAttempt).update({"attempted_at": datetime.utcnow() - timedelta(minutes=16)}); env.commit()
    login(perm.ADMIN)


def test_change_password(env):
    c, other = login(perm.ACCOUNTANT), login(perm.ACCOUNTANT)
    env.query(User).filter(User.email == EMAIL[perm.ACCOUNTANT]).update({"password_changed_at": None}); env.commit()
    change = lambda cur, new: c.post(f"{API}/auth/change-password", json={"current_password": cur, "new_password": new})
    assert change("wrong", "Brand-New-Pass-9").status_code == 400
    for weak in ("short", "Anything-Pass123!", EMAIL[perm.ACCOUNTANT], PASSWORD, "x" * 80):
        assert change(PASSWORD, weak).status_code == 400
    r = change(PASSWORD, "Brand-New-Pass-9")
    assert r.status_code == 200 and me(r.json()["access_token"]) == 200
    # A token from before the change stops working.
    user = env.query(User).filter(User.email == EMAIL[perm.ACCOUNTANT]).first(); env.refresh(user)
    user.password_changed_at = datetime.utcnow() + timedelta(seconds=5); env.commit()
    assert other.get(f"{API}/auth/me").status_code == 401


def test_source_code_contains_no_login_passwords():
    from app.database import init_db as seeding
    assert '"password":' not in open(seeding.__file__, encoding="utf-8").read()


# ── Permissions ─────────────────────────────────────────────────────────────

def test_every_route_needs_a_sign_in_and_has_a_rule():
    c, checked = TestClient(app), 0
    for path, ops in app.openapi()["paths"].items():
        for method in ops:
            if not path.startswith(API) or path in (f"{API}/auth/login", f"{API}/auth/logout"):
                continue
            url = path.replace("{", "").replace("}", "")
            assert c.request(method.upper(), url).status_code == 401, f"{method} {path} is open"
            if "/auth/" not in path and "/uploads/" not in path:
                roles = perm.allowed_roles(method.upper(), url.removeprefix(API))
                assert roles and perm.ADMIN in roles, f"{method} {path} has no rule for Administrator"
            checked += 1
    assert checked > 190


@pytest.mark.parametrize("role,refused,allowed", [
    (perm.MAINTENANCE,
     ["DELETE /properties/x", "PUT /properties/x", "DELETE /tenants/x", "GET /tenants/x", "POST /tenants/", "GET /leases/",
      "GET /rental-receipts/", "GET /pdc-received/", "GET /pdc-issued", "GET /pdc-issued/bank-accounts", "GET /expenses",
      "GET /loans/payment-vouchers", "GET /dashboard/md", "GET /dashboard/finance", "GET /investment/dashboard",
      "GET /ownership/legal-owners", "GET /labour-camp/residents", "GET /bank-ledger/balances", "GET /title-deeds"],
     ["/maintenance-tickets", "/maintenance-tickets/categories", "/properties", "/tenants/", "/dashboard/maintenance", "/alerts/active"]),
    (perm.CAMP,
     ["DELETE /properties/x", "GET /pdc-issued", "POST /pdc-issued/bank-accounts", "GET /expenses", "GET /loans",
      "GET /dashboard/md", "GET /ownership/records", "GET /bank-ledger/balances", "PATCH /pdc-received/x/attachment",
      "GET /title-deeds", "GET /maintenance-tickets"],
     ["/tenants/", "/leases/", "/rental-receipts/", "/pdc-received/", "/labour-camp/units", "/labour-camp/residents",
      "/labour-camp/cash-receipts", "/ownership/legal-owners", "/properties", "/dashboard/labour-camp"]),
    (perm.AI_ADMIN, ["GET /tenants/", "GET /properties", "GET /expenses", "GET /leases/"], ["/alerts/active"]),
    (perm.ACCOUNTANT, ["GET /dashboard/md", "GET /master/approval-limits"],
     ["/expenses", "/loans/payment-vouchers", "/bank-ledger/balances", "/dashboard/finance", "/investment/dashboard",
      "/pdc-issued", "/title-deeds", "/ownership/records", "/properties"]),
])
def test_roles(env, role, refused, allowed):
    c = login(role)
    for item in refused:
        method, path = item.split()
        assert c.request(method, API + path, json={}).status_code == 403, f"{role} could {item}"
    for path in allowed:
        assert c.get(API + path).status_code == 200, f"{role} lost {path}"


@pytest.mark.parametrize("role", [perm.ADMIN, perm.MD])
def test_managers_can_read_everything(env, role):
    c = login(role)
    for path in ("/properties", "/tenants/", "/leases/", "/expenses", "/loans", "/pdc-issued", "/pdc-received/", "/ownership/records",
                 "/title-deeds", "/maintenance-tickets", "/labour-camp/units", "/dashboard/md", "/dashboard/finance", "/dashboard/property",
                 "/dashboard/labour-camp", "/master/approval-limits", "/master/notification-templates", "/bank-ledger/balances"):
        assert c.get(API + path).status_code == 200, path


def test_personal_details_are_hidden_from_roles_that_only_need_a_name(env):
    env.add_all([Tenant(full_name="Tom", tenant_type="Individual", id_number="784-1", passport_number="P1", phone="050"),
                 LegalOwner(owner_type="Individual", full_name="Ali", id_number="784-2", bank_account_number="AE1")])
    env.commit()
    t = login(perm.MAINTENANCE).get(f"{API}/tenants/").json()[0]
    assert (t["full_name"], t["phone"], t["id_number"], t["passport_number"]) == ("Tom", "050", None, None)
    assert login(perm.CAMP).get(f"{API}/tenants/").json()[0]["id_number"] == "784-1"
    o = login(perm.CAMP).get(f"{API}/ownership/legal-owners").json()[0]
    assert (o["full_name"], o["id_number"], o["bank_account_number"]) == ("Ali", None, None)
    assert login(perm.ACCOUNTANT).get(f"{API}/ownership/legal-owners").json()[0]["bank_account_number"] == "AE1"


def test_ai_assistant_keeps_finance_answers_to_office_roles(env):
    ask = lambda role, q: login(role).post(f"{API}/ai/chat", json={"prompt": q}).json()
    for q in ("due this week", "total portfolio value", "which bank account"):
        assert "I am your" in ask(perm.MAINTENANCE, q)["answer"] or "Portfolio Overview" in ask(perm.MAINTENANCE, q)["answer"]
    assert "I am your" not in ask(perm.MD, "cheques due this week")["answer"]


# ── Files ───────────────────────────────────────────────────────────────────

def upload(c, name, content, kind="file", mime="image/png"):
    return c.post(f"{API}/upload/{kind}", files={"file": (name, content, mime)})


def test_uploaded_files_need_a_sign_in(env):
    c = login(perm.CAMP)
    url = API + upload(c, "id.png", PNG).json()["url"]
    assert TestClient(app).get(url).status_code == 401
    browser = TestClient(app, cookies=c.cookies)  # what an <img> or link sends: the cookie only
    r = browser.get(url)
    assert r.status_code == 200 and r.content == PNG and r.headers["x-content-type-options"] == "nosniff"
    assert browser.get(f"{API}/tenants/").status_code == 401  # the cookie opens files and nothing else


def test_files_outside_the_upload_folder_cannot_be_read(env):
    c = login(perm.ADMIN)
    open(os.path.join(os.path.dirname(os.path.realpath(settings.UPLOAD_DIR)), "secret.txt"), "w").write("x")
    for path in ("..%2fsecret.txt", "%2e%2e/secret.txt", "..%5csecret.txt", "x/..%2f..%2fsecret.txt"):
        assert c.get(f"{API}/uploads/{path}").status_code == 404


def test_dangerous_uploads_are_refused(env):
    c = login(perm.CAMP)
    html = b"<script>alert(1)</script>"
    for name, body in (("a.html", html), ("a.svg", html), ("a.png", html), ("a.exe", b"MZ"), ("a.php", PNG), ("noext", PNG)):
        assert upload(c, name, body).status_code == 400, name
    assert upload(c, "a.pdf", b"%PDF-1.4 x", "image").status_code == 400
    assert upload(c, "a.PDF", b"%PDF-1.4 x").status_code == 201
    before = len(os.listdir(settings.UPLOAD_DIR))
    assert upload(c, "big.png", PNG + b"0" * (1024 * 1024)).status_code == 413
    assert len(os.listdir(settings.UPLOAD_DIR)) == before  # nothing left behind


def test_other_websites_cannot_read_the_api():
    r = TestClient(app).get("/health", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in r.headers
