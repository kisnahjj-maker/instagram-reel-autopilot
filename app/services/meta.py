"""Meta Graph API client — official Instagram Platform endpoints only.

Docs: https://developers.facebook.com/docs/instagram-api
      https://developers.facebook.com/docs/instagram-content-publishing

Endpoints used (all official, versioned via GRAPH_API_VERSION):
  GET  /oauth/access_token                     — code → short-lived token
  GET  /oauth/access_token&grant_type=fb_exchange_token — → long-lived token
  GET  /me/accounts                            — pages the user manages
  GET  /{page-id}?fields=instagram_business_account — IG user id
  GET  /{ig-user-id}?fields=id,username,account_type
  POST /{ig-user-id}/media                     — create REELS container
  GET  /{container-id}?fields=status_code,status — poll container
  POST /{ig-user-id}/media_publish             — publish finished container
  GET  /{media-id}/insights                    — reach/likes/comments/saves
  DEL  /{media-id}                             — (cleanup helper)
"""
from __future__ import annotations

import logging
from typing import Any

import httpx

from app.config import settings

log = logging.getLogger("meta")


class MetaAPIError(RuntimeError):
    def __init__(self, message: str, *, code: int | None = None, http_status: int | None = None,
                 body: dict | Any | None = None):
        super().__init__(message)
        self.code = code
        self.http_status = http_status
        self.body = body


class MetaClient:
    """Thin Graph API wrapper. One instance per call-site is fine (stateless
    besides the token passed per request)."""

    def __init__(self, token: str | None = None, timeout: float = 30.0):
        self.token = token
        self.base = f"https://graph.facebook.com/{settings.graph_api_version}"
        self._timeout = timeout

    # -- low level ---------------------------------------------------------
    def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        token: str | None = None,
    ) -> dict[str, Any]:
        params = dict(params or {})
        tok = token or self.token
        if tok:
            params["access_token"] = tok
        url = path if path.startswith("http") else f"{self.base}/{path.lstrip('/')}"
        try:
            with httpx.Client(timeout=self._timeout, follow_redirects=False) as client:
                resp = client.request(method, url, params=params)
        except httpx.HTTPError as exc:
            raise MetaAPIError(f"Network error calling Meta: {exc}") from exc

        try:
            data = resp.json()
        except ValueError:
            data = {"raw": resp.text[:500]}

        if resp.status_code >= 400 or (isinstance(data, dict) and "error" in data):
            err = (data or {}).get("error", {}) if isinstance(data, dict) else {}
            msg = err.get("message", f"Meta API HTTP {resp.status_code}")
            raise MetaAPIError(
                msg,
                code=err.get("code"),
                http_status=resp.status_code,
                body=data,
            )
        return data

    # -- OAuth -------------------------------------------------------------
    def exchange_code(self, code: str, redirect_uri: str) -> dict[str, Any]:
        """Short-lived user token from the OAuth redirect code."""
        return self._request(
            "GET",
            "oauth/access_token",
            params={
                "client_id": settings.meta_app_id,
                "client_secret": settings.meta_app_secret,
                "redirect_uri": redirect_uri,
                "code": code,
            },
        )

    def exchange_long_lived(self, short_token: str) -> dict[str, Any]:
        """Short-lived → long-lived user token (~60 days)."""
        return self._request(
            "GET",
            "oauth/access_token",
            params={
                "grant_type": "fb_exchange_token",
                "client_id": settings.meta_app_id,
                "client_secret": settings.meta_app_secret,
                "fb_exchange_token": short_token,
            },
        )

    def refresh_long_lived(self, long_token: str) -> dict[str, Any]:
        """Refresh a long-lived user token (do this before expiry)."""
        return self.exchange_long_lived(long_token)

    # -- Identity ----------------------------------------------------------
    def get_pages(self, user_token: str) -> list[dict[str, Any]]:
        data = self._request("GET", "me/accounts", params={"fields": "id,name,access_token"},
                             token=user_token)
        return data.get("data", [])

    def get_page_ig_user(self, page_id: str, page_token: str) -> dict[str, Any]:
        return self._request(
            "GET",
            page_id,
            params={"fields": "instagram_business_account{id,username,account_type}"},
            token=page_token,
        )

    def get_ig_profile(self, ig_user_id: str, token: str) -> dict[str, Any]:
        return self._request(
            "GET", ig_user_id,
            params={"fields": "id,username,account_type,name"}, token=token,
        )

    # -- Content Publishing (REELS) ---------------------------------------
    def create_reel_container(
        self,
        ig_user_id: str,
        *,
        video_url: str,
        caption: str,
        share_to_feed: bool = False,
        cover_url: str | None = None,
        access_token: str | None = None,
    ) -> dict[str, Any]:
        """POST /{ig-user-id}/media — create a REELS media container.

        The video_url must be a publicly fetchable HTTPS URL (constraint:
        never localhost). Processing happens asynchronously → poll status.
        """
        params: dict[str, Any] = {
            "media_type": "REELS",
            "video_url": video_url,
            "caption": caption[:2200],  # IG caption limit 2200 chars
            "share_to_feed": "true" if share_to_feed else "false",
        }
        if cover_url:
            params["cover_url"] = cover_url
        return self._request(
            "POST", f"{ig_user_id}/media", params=params, token=access_token
        )

    def get_container_status(self, container_id: str, access_token: str | None = None) -> dict[str, Any]:
        """GET /{container-id}?fields=status_code,status

        status_code ∈ FINISHED | IN_PROGRESS | ERROR | EXPIRED | PUBLISHED
        """
        return self._request(
            "GET", container_id,
            params={"fields": "status_code,status"}, token=access_token,
        )

    def publish_container(self, ig_user_id: str, creation_id: str,
                          access_token: str | None = None) -> dict[str, Any]:
        """POST /{ig-user-id}/media_publish"""
        return self._request(
            "POST", f"{ig_user_id}/media_publish",
            params={"creation_id": creation_id}, token=access_token,
        )

    def delete_media(self, media_id: str, access_token: str | None = None) -> dict[str, Any]:
        return self._request("DELETE", media_id, token=access_token)

    # -- Insights ----------------------------------------------------------
    def get_media_insights(self, media_id: str, metrics: list[str],
                           access_token: str | None = None) -> dict[str, Any]:
        """GET /{media-id}/insights?metric=...&period=lifetime"""
        return self._request(
            "GET", f"{media_id}/insights",
            params={"metric": ",".join(metrics), "period": "lifetime"},
            token=access_token,
        )


def get_meta_client(token: str | None = None) -> MetaClient:
    return MetaClient(token=token)
