# Analytics HTTP surface lives in pages.py (GET /analytics) plus
# POST /analytics/refresh in drafts.py. This module is kept for future
# JSON endpoints (e.g. /api/analytics).
from fastapi import APIRouter

router = APIRouter(prefix="/api", tags=["api"])
