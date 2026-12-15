"""
Uploaded files (IDs, passports, cheques, contracts).

Browsers cannot add a login token to an <img> or a link, so signing in also sets an
HttpOnly cookie that works only for this path. The rest of the API ignores that cookie.
"""
import os
from typing import Optional

from fastapi import APIRouter, Cookie, Depends, Header, HTTPException
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.api.deps import user_from_token
from app.core.config import settings
from app.database.session import get_db

router = APIRouter()
FILE_COOKIE = "aigpms_files"
INLINE_TYPES = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".pdf"}


@router.get("/{file_path:path}")
def get_uploaded_file(
    file_path: str,
    authorization: Optional[str] = Header(None),
    aigpms_files: Optional[str] = Cookie(None),
    db: Session = Depends(get_db),
):
    bearer = authorization[7:] if authorization and authorization.lower().startswith("bearer ") else None
    user_from_token(db, bearer or aigpms_files)

    root = os.path.realpath(settings.UPLOAD_DIR)
    full = os.path.realpath(os.path.join(root, file_path))
    if not full.startswith(root + os.sep) or not os.path.isfile(full):
        raise HTTPException(status_code=404, detail="File not found")
    inline = os.path.splitext(full)[1].lower() in INLINE_TYPES
    return FileResponse(
        full, filename=os.path.basename(full), content_disposition_type="inline" if inline else "attachment",
        headers={"Cache-Control": "private, max-age=300"},
    )
