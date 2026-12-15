"""
Who may call which API route.

Every business route passes through `enforce_permissions`. Rules are checked top to bottom
and the first match decides; a route with no rule is refused, so a new endpoint stays closed
until it is added here. Endpoints may narrow access further with `require_roles`.

The screens each role can open are listed in frontend/src/App.tsx — keep the two in step.
"""
import re
from typing import FrozenSet, List, Optional, Tuple

from fastapi import Depends, HTTPException, Request, status

from app.api.deps import get_current_active_user
from app.core.config import settings
from app.models.auth import User

ADMIN, MD, ACCOUNTANT = "Administrator", "Managing Director", "Accountant"
CAMP, MAINTENANCE, AI_ADMIN = "Camp Supervisor", "Maintenance Staff", "AI Administrator"

OFFICE = frozenset({ADMIN, MD, ACCOUNTANT})
MANAGERS = frozenset({ADMIN, MD})
OFFICE_CAMP = OFFICE | {CAMP}
OFFICE_MAINTENANCE = OFFICE | {MAINTENANCE}
STAFF = OFFICE | {CAMP, MAINTENANCE}
EVERYONE = STAFF | {AI_ADMIN}

READ = "GET"
WRITE = "POST|PUT|PATCH|DELETE"
ANY = f"{READ}|{WRITE}"

# (methods, path after /api/v1, roles)
RULES: List[Tuple[str, str, FrozenSet[str]]] = [
    (ANY, r"/upload/(image|file)", EVERYONE),
    (ANY, r"/alerts(/.*)?", EVERYONE),          # the endpoint filters what each role sees
    (ANY, r"/ai/(chat|query)", EVERYONE),       # the endpoint filters what each role may ask

    (ANY, r"/master/(approval-limits|notification-templates)(/.*)?", MANAGERS),
    (ANY, r"/master/suppliers(/.*)?", OFFICE),
    (READ, r"/master(/.*)?", EVERYONE),
    (WRITE, r"/master(/.*)?", OFFICE),          # narrowed per endpoint

    (READ, r"/properties(/.*)?", STAFF),
    (WRITE, r"/properties(/.*)?", OFFICE),
    (ANY, r"/title-deeds(/.*)?", OFFICE),
    (ANY, r"/investment(/.*)?", OFFICE),
    (READ, r"/ownership/legal-owners", OFFICE_CAMP),   # contract form; details hidden from Camp
    (ANY, r"/ownership(/.*)?", OFFICE),

    (READ, r"/tenants/?", STAFF),               # maintenance form; details hidden from Maintenance
    (ANY, r"/tenants(/.*)?", OFFICE_CAMP),
    (ANY, r"/leases(/.*)?", OFFICE_CAMP),
    (ANY, r"/rental-receipts(/.*)?", OFFICE_CAMP),
    (READ, r"/pdc-received(/.*)?", OFFICE_CAMP),
    (WRITE, r"/pdc-received(/.*)?", OFFICE),

    (ANY, r"/pdc-issued(/.*)?", OFFICE),
    (ANY, r"/expenses(/.*)?", OFFICE),
    (ANY, r"/loans(/.*)?", OFFICE),
    (ANY, r"/bank-ledger(/.*)?", OFFICE),

    (ANY, r"/maintenance-tickets(/.*)?", OFFICE_MAINTENANCE),
    (ANY, r"/labour-camp(/.*)?", OFFICE_CAMP),

    (READ, r"/dashboard/md", MANAGERS),
    (READ, r"/dashboard/(finance|property)", OFFICE),
    (READ, r"/dashboard/maintenance", OFFICE_MAINTENANCE),
    (READ, r"/dashboard/labour-camp", OFFICE_CAMP),
]


def allowed_roles(method: str, path: str) -> Optional[FrozenSet[str]]:
    for methods, pattern, roles in RULES:
        if re.fullmatch(methods, method) and re.fullmatch(pattern, path):
            return roles
    return None


def enforce_permissions(request: Request, current_user: User = Depends(get_current_active_user)) -> User:
    path = request.url.path.removeprefix(settings.API_V1_STR)
    roles = allowed_roles(request.method, path)
    if not roles or current_user.role.role_name not in roles:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access Denied: You do not have permission to access this resource.",
        )
    return current_user
