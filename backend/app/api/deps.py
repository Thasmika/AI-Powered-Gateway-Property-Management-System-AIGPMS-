from typing import Optional

from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session

from app.core import security
from app.core.config import settings
from app.database.session import get_db
from app.models.auth import User

oauth2_scheme = OAuth2PasswordBearer(tokenUrl=f"{settings.API_V1_STR}/auth/login")


def user_from_token(db: Session, token: Optional[str]) -> User:
    """
    The active user a token belongs to, or 401. Role and status are read from the database,
    so a role change or deactivation takes effect at once, and a token issued before the
    last password change no longer works.
    """
    payload = security.decode_access_token(token) if token else None
    user = db.query(User).filter(User.user_id == payload["user_id"]).first() if payload else None
    if not user or user.status != "Active" or (
        user.password_changed_at and payload["iat"] < security.epoch(user.password_changed_at)
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Could not validate credentials",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user


def get_current_user(db: Session = Depends(get_db), token: str = Depends(oauth2_scheme)) -> User:
    return user_from_token(db, token)


def get_current_active_user(current_user: User = Depends(get_current_user)) -> User:
    if current_user.status != "Active":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Inactive user")
    return current_user


class RoleChecker:
    def __init__(self, allowed_roles: list[str]):
        self.allowed_roles = allowed_roles

    def __call__(self, current_user: User = Depends(get_current_active_user)) -> User:
        if current_user.role.role_name not in self.allowed_roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Access Denied: You do not have permission to access this resource."
            )
        return current_user


def require_roles(allowed_roles: list[str]):
    """Factory that returns a RoleChecker dependency for the given role list.

    Usage in endpoint:
        current_user = Depends(require_roles(["Administrator", "Managing Director"]))
    """
    return RoleChecker(allowed_roles=allowed_roles)
