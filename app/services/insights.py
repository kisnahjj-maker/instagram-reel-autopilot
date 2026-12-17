"""Insights: fetch lifetime metrics for published reels and store snapshots.

Official endpoint: GET /{ig-media-id}/insights?metric=reach,likes,comments,
shares,saved&period=lifetime  (metrics validated per media type by Meta —
unsupported metrics are retried one-by-one so one bad metric can't fail all).
"""
from __future__ import annotations

import logging
from typing import Any

from sqlalchemy.orm import Session as DbSession

from app.models import InstagramConnection, InsightSnapshot, Reel, User, utcnow
from app.services.crypto import decrypt
from app.services.meta import MetaAPIError, get_meta_client

log = logging.getLogger("insights")

# Meta metric name → our column
METRIC_MAP = {
    "reach": "reach",
    "impressions": "impressions",
    "likes": "likes",
    "comments": "comments",
    "saved": "saves",
    "saves": "saves",
    "shares": "shares",
}
REQUESTED = ["reach", "likes", "comments", "shares", "saved"]


def _extract(payload: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for item in payload.get("data", []):
        name = item.get("name")
        value = item.get("values", [{}])[0].get("value")
        col = METRIC_MAP.get(name)
        if col and isinstance(value, (int, float)):
            out[col] = int(value)
    return out


def fetch_reel_insights(db: DbSession, user: User, reel: Reel) -> InsightSnapshot | None:
    if not reel.ig_media_id:
        return None
    conn = (
        db.query(InstagramConnection)
        .filter(InstagramConnection.user_id == user.id)
        .first()
    )
    if conn is None:
        return None
    token = decrypt(conn.access_token_enc)
    client = get_meta_client(token)

    data: dict[str, Any] = {}
    try:
        payload = client.get_media_insights(reel.ig_media_id, REQUESTED)
        data = _extract(payload)
    except MetaAPIError:
        # Fallback: fetch metrics individually (some are media-type specific).
        for m in REQUESTED:
            try:
                payload = client.get_media_insights(reel.ig_media_id, [m])
                data.update(_extract(payload))
            except MetaAPIError as exc:
                log.debug("metric %s unavailable for media %s: %s",
                          m, reel.ig_media_id, exc)

    snap = InsightSnapshot(
        reel_id=reel.id,
        user_id=user.id,
        reach=data.get("reach"),
        impressions=data.get("impressions"),
        likes=data.get("likes"),
        comments=data.get("comments"),
        saves=data.get("saves"),
        shares=data.get("shares"),
        raw=data,
        fetched_at=utcnow(),
    )
    db.add(snap)
    db.commit()
    return snap


def refresh_all_for_user(db: DbSession, user: User) -> int:
    """Fetch insights for every published reel of this user. Returns count."""
    reels = (
        db.query(Reel)
        .filter(Reel.user_id == user.id, Reel.ig_media_id.isnot(None))
        .all()
    )
    count = 0
    for reel in reels:
        try:
            if fetch_reel_insights(db, user, reel):
                count += 1
        except Exception as exc:  # keep going on per-reel failures
            log.warning("insights failed for reel %s: %s", reel.id, exc)
    return count
