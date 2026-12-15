import os
import uuid

from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, status

from app.core.config import settings
from app.api import deps
from app.models.auth import User

router = APIRouter()

IMAGE_TYPES = {".jpg", ".jpeg", ".png", ".gif", ".webp"}
ZIP_BASED = {".docx", ".xlsx"}
OLE_BASED = {".doc", ".xls"}
DOCUMENT_TYPES = IMAGE_TYPES | ZIP_BASED | OLE_BASED | {".pdf"}


def _content_matches(extension: str, head: bytes) -> bool:
    """The first bytes must be what the extension says, so a renamed web page or program is refused."""
    if extension in (".jpg", ".jpeg"):
        return head.startswith(b"\xff\xd8\xff")
    if extension == ".png":
        return head.startswith(b"\x89PNG\r\n\x1a\n")
    if extension == ".gif":
        return head.startswith((b"GIF87a", b"GIF89a"))
    if extension == ".webp":
        return head.startswith(b"RIFF") and head[8:12] == b"WEBP"
    if extension == ".pdf":
        return b"%PDF-" in head
    if extension in ZIP_BASED:
        return head.startswith(b"PK\x03\x04")
    return head.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1")


def _save(file: UploadFile, allowed: set) -> dict:
    extension = os.path.splitext(file.filename or "")[1].lower()
    if extension not in allowed:
        raise HTTPException(status_code=400, detail=f"This file type is not allowed. Use: {', '.join(sorted(allowed))}")
    if not _content_matches(extension, file.file.read(1024)):
        raise HTTPException(status_code=400, detail="The file content does not match its type.")
    file.file.seek(0)

    limit = settings.MAX_UPLOAD_SIZE_MB * 1024 * 1024
    name = f"{uuid.uuid4()}{extension}"
    path = os.path.join(settings.UPLOAD_DIR, name)
    size = 0
    try:
        with open(path, "xb") as out:
            while chunk := file.file.read(1024 * 1024):
                size += len(chunk)
                if size > limit:
                    raise HTTPException(status_code=413, detail=f"File is larger than {settings.MAX_UPLOAD_SIZE_MB} MB.")
                out.write(chunk)
    except BaseException:
        if os.path.exists(path):
            os.remove(path)
        raise
    return {"url": f"/uploads/{name}"}


@router.post("/image", status_code=status.HTTP_201_CREATED)
def upload_image(file: UploadFile = File(...), current_user: User = Depends(deps.get_current_active_user)):
    """Upload an image. Returns the URL path to access it."""
    return _save(file, IMAGE_TYPES)


@router.post("/file", status_code=status.HTTP_201_CREATED)
def upload_file(file: UploadFile = File(...), current_user: User = Depends(deps.get_current_active_user)):
    """Upload a document or image. Returns the URL path to access it."""
    return _save(file, DOCUMENT_TYPES)
