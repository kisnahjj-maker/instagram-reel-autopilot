"""Media bytes for Meta's server-side video fetcher.

This is the ONE unauthenticated route in the app (documented exception):
Meta's crawlers have no cookies. Access is still gated by an HMAC-signed,
expiring capability URL (?exp=&sig=) generated at publish time — the path
itself is a random UUID, unguessable, and the signature is required.
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse

from app.security import verify_media_sig
from app.services.storage import get_storage

router = APIRouter(prefix="/media", tags=["media"])


@router.get("/{relpath:path}")
def serve_media(request: Request, relpath: str):
    exp = request.query_params.get("exp")
    sig = request.query_params.get("sig")
    if not verify_media_sig(relpath, exp, sig):
        raise HTTPException(status_code=403, detail="Missing or invalid media signature")
    path = get_storage().local_path(relpath)
    if path is None:
        # S3 backend: local serving not applicable; redirect to presigned URL.
        raise HTTPException(status_code=404, detail="Not served locally (S3 backend)")
    if not path.exists():
        raise HTTPException(status_code=404, detail="Not found")
    media_type = "video/mp4" if path.suffix == ".mp4" else "image/jpeg"
    return FileResponse(path, media_type=media_type, filename=path.name)
