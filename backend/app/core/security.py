import calendar
import secrets
from datetime import datetime, timedelta
from typing import Any, Optional, Union

import bcrypt
from jose import JWTError, jwt

from app.core.config import settings

MIN_PASSWORD_LENGTH = 10
MAX_PASSWORD_BYTES = 72  # bcrypt ignores anything after this
# Words that make a password easy to guess, including every password this system once shipped with.
EASY_PARTS = ("pass123", "password", "gateway", "aigpms", "12345")

# Compared against when the email is unknown, so both cases take the same time.
_UNKNOWN_USER_HASH = bcrypt.hashpw(secrets.token_hex(16).encode(), bcrypt.gensalt()).decode()


def verify_password(plain_password: str, hashed_password: Optional[str]) -> bool:
    try:
        return bcrypt.checkpw(plain_password.encode("utf-8"), (hashed_password or _UNKNOWN_USER_HASH).encode("utf-8"))
    except ValueError:
        return False


def get_password_hash(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def password_problem(password: str, email: str = "") -> Optional[str]:
    """Why a new password is not acceptable, or None."""
    if len(password) < MIN_PASSWORD_LENGTH:
        return f"Password must be at least {MIN_PASSWORD_LENGTH} characters."
    if len(password.encode("utf-8")) > MAX_PASSWORD_BYTES:
        return "Password is too long."
    lowered = password.lower()
    if any(part in lowered for part in EASY_PARTS) or lowered in (email.lower(), email.lower().split("@")[0]):
        return "This password is too easy to guess. Choose another one."
    return None


def epoch(moment: datetime) -> int:
    """Seconds since 1970 for a naive UTC datetime."""
    return calendar.timegm(moment.timetuple())


def create_access_token(
    subject: Union[str, Any], role_name: str, user_id: str, expires_delta: timedelta = None
) -> str:
    now = datetime.utcnow()
    expire = now + (expires_delta or timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES))
    return jwt.encode(
        {"exp": epoch(expire), "iat": epoch(now), "sub": str(subject), "role_name": role_name, "user_id": user_id},
        settings.SECRET_KEY, algorithm=settings.ALGORITHM,
    )


def decode_access_token(token: str) -> Optional[dict]:
    """The token's contents if its signature and expiry are valid, otherwise None."""
    try:
        payload = jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
    except JWTError:
        return None
    if not payload.get("user_id") or not isinstance(payload.get("iat"), int) or not payload.get("exp"):
        return None
    return payload
