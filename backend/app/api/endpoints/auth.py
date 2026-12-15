from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy.orm import Session

from app.api import deps
from app.api.endpoints.files import FILE_COOKIE
from app.core import security
from app.core.config import settings
from app.database.session import get_db
from app.models.auth import LoginAttempt, User
from app.schemas.auth import PasswordChange, Token, UserLogin, UserOut
from app.services.audit import create_audit_log

router = APIRouter()

WINDOW = timedelta(minutes=15)
MAX_FAILURES_PER_ACCOUNT_AND_IP = 5
MAX_FAILURES_PER_IP = 20
MAX_FAILURES_PER_ACCOUNT = 50


def client_ip(request: Request) -> str:
    """The caller's address. X-Real-IP is believed only when it was set by the local nginx."""
    peer = request.client.host if request.client else "unknown"
    if peer in ("127.0.0.1", "::1"):
        return (request.headers.get("x-real-ip") or peer)[:64]
    return peer


def _is_https(request: Request) -> bool:
    return "https" in (request.url.scheme, request.headers.get("x-forwarded-proto"))


def _set_file_cookie(request: Request, response: Response, token: str) -> None:
    response.set_cookie(
        FILE_COOKIE, token, max_age=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        path=f"{settings.API_V1_STR}/uploads", httponly=True, samesite="strict", secure=_is_https(request),
    )


def _check_not_blocked(db: Session, email: str, ip: str) -> None:
    since = datetime.utcnow() - WINDOW
    recent = db.query(LoginAttempt).filter(LoginAttempt.attempted_at >= since)
    by_ip = recent.filter(LoginAttempt.ip_address == ip)
    if (
        by_ip.filter(LoginAttempt.email == email).count() >= MAX_FAILURES_PER_ACCOUNT_AND_IP
        or by_ip.count() >= MAX_FAILURES_PER_IP
        or recent.filter(LoginAttempt.email == email).count() >= MAX_FAILURES_PER_ACCOUNT
    ):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many failed attempts. Please wait 15 minutes and try again.",
        )


def _record_failure(db: Session, email: str, ip: str) -> None:
    db.query(LoginAttempt).filter(LoginAttempt.attempted_at < datetime.utcnow() - timedelta(days=1)).delete()
    db.add(LoginAttempt(email=email, ip_address=ip))
    db.commit()


def _clear_failures(db: Session, email: str, ip: str) -> None:
    db.query(LoginAttempt).filter(LoginAttempt.email == email, LoginAttempt.ip_address == ip).delete()


@router.post("/login", response_model=Token)
def login(payload: UserLogin, request: Request, response: Response, db: Session = Depends(get_db)):
    email, ip = payload.email.lower()[:100], client_ip(request)
    _check_not_blocked(db, email, ip)

    user = db.query(User).filter(User.email == payload.email).first()
    if not security.verify_password(payload.password, user.password_hash if user else None) or not user:
        _record_failure(db, email, ip)
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Incorrect email or password")
    if user.status != "Active":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="User account is inactive")

    _clear_failures(db, email, ip)
    access_token = security.create_access_token(
        subject=user.email, role_name=user.role.role_name, user_id=user.user_id)
    create_audit_log(db=db, user_id=user.user_id, action="User Login", module="Auth",
                     old_value=None, new_value=f"User logged in from {ip}")
    _set_file_cookie(request, response, access_token)
    return {
        "access_token": access_token,
        "token_type": "bearer",
        "role_name": user.role.role_name,
        "full_name": user.full_name,
    }


@router.get("/me", response_model=UserOut)
def read_current_user(
    request: Request, response: Response, token: str = Depends(deps.oauth2_scheme),
    current_user: User = Depends(deps.get_current_active_user),
):
    _set_file_cookie(request, response, token)
    return current_user


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(response: Response):
    response.delete_cookie(FILE_COOKIE, path=f"{settings.API_V1_STR}/uploads")


@router.post("/change-password", response_model=Token)
def change_password(
    data: PasswordChange, request: Request, response: Response, db: Session = Depends(get_db),
    current_user: User = Depends(deps.get_current_active_user),
):
    """Change your own password. Every other signed-in device is signed out."""
    email, ip = current_user.email.lower(), client_ip(request)
    _check_not_blocked(db, email, ip)
    if not security.verify_password(data.current_password, current_user.password_hash):
        _record_failure(db, email, ip)
        raise HTTPException(status_code=400, detail="Current password is incorrect.")
    problem = security.password_problem(data.new_password, current_user.email)
    if not problem and data.new_password == data.current_password:
        problem = "The new password must be different from the current one."
    if problem:
        raise HTTPException(status_code=400, detail=problem)

    _clear_failures(db, email, ip)
    current_user.password_hash = security.get_password_hash(data.new_password)
    current_user.password_changed_at = datetime.utcnow()
    db.commit()
    create_audit_log(db=db, user_id=current_user.user_id, action="Change Password", module="Auth",
                     new_value=f"Password changed from {ip}")
    access_token = security.create_access_token(
        subject=current_user.email, role_name=current_user.role.role_name, user_id=current_user.user_id)
    _set_file_cookie(request, response, access_token)
    return {
        "access_token": access_token, "token_type": "bearer",
        "role_name": current_user.role.role_name, "full_name": current_user.full_name,
    }
