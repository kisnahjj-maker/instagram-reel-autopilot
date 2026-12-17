"""Application configuration — all secrets come from environment / .env only."""
from __future__ import annotations

import os
import shutil
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent


def _discover_binary(cfg_value: str, name: str) -> str:
    """Resolve ffmpeg/ffprobe: explicit config > PATH > local ./bin > static-ffmpeg."""
    if cfg_value and cfg_value != name:
        return cfg_value
    found = shutil.which(name)
    if found:
        return found
    local = BASE_DIR / "bin" / name
    if local.exists():
        return str(local)
    try:  # static-ffmpeg pip package (workspace fallback)
        import static_ffmpeg.run as sfr

        ff, fp = sfr.get_or_fetch_platform_executables_else_raise()
        return ff if name == "ffmpeg" else fp
    except Exception:
        return name  # let subprocess fail loudly later


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=str(BASE_DIR / ".env"), extra="ignore")

    app_name: str = "Instagram Reel Autopilot"
    env: str = "dev"
    debug: bool = True
    allowed_hosts: str = "127.0.0.1,localhost"
    public_base_url: str = "http://127.0.0.1:8000"
    database_url: str = f"sqlite:///{BASE_DIR / 'storage' / 'app.db'}"

    secret_key: str = "dev-only-secret-key-change-me"
    token_encryption_key: str = ""  # Fernet key; generated for dev if missing

    session_cookie_name: str = "autopilot_session"
    session_ttl_hours: int = 168
    session_cookie_secure: bool = False
    # "lax" (default) or "none". "none" is only needed when the app is embedded
    # in a cross-site frame (hosted preview / iframe widget); browsers then
    # require Secure too — cookie_secure handles that automatically.
    session_cookie_samesite: str = "lax"
    # "deny" -> X-Frame-Options: DENY. Otherwise a CSP frame-ancestors source
    # list, e.g. "https://app.example.com" — required to run inside an embed.
    frame_ancestors: str = "deny"

    rate_limit_global_per_min: int = 300
    rate_limit_auth_per_min: int = 5
    rate_limit_render_per_min: int = 10
    rate_limit_publish_per_min: int = 20

    max_upload_mb: int = 10
    allowed_image_mime: str = "image/jpeg,image/png,image/webp"

    ffmpeg_path: str = "ffmpeg"
    ffprobe_path: str = "ffprobe"
    font_file: str = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
    music_dir: str = "./assets/music"
    reel_min_seconds: int = 15
    reel_max_seconds: int = 30
    reel_default_seconds: int = 20

    storage_backend: str = "local"  # local | s3
    s3_endpoint_url: str | None = None
    s3_bucket: str = ""
    s3_access_key_id: str = ""
    s3_secret_access_key: str = ""
    s3_region: str = "auto"
    video_url_ttl_seconds: int = 604800

    meta_app_id: str = ""
    meta_app_secret: str = ""
    meta_redirect_uri: str = "http://127.0.0.1:8000/instagram/callback"
    graph_api_version: str = "v21.0"
    meta_scopes: str = (
        "instagram_business_basic,instagram_business_content_publish,"
        "instagram_business_manage_insights,pages_show_list,pages_read_engagement"
    )

    auto_publish_default: bool = False
    kill_switch_default: bool = False

    # ---- derived helpers -------------------------------------------------
    @property
    def base_dir(self) -> Path:
        return BASE_DIR

    @property
    def storage_dir(self) -> Path:
        d = BASE_DIR / "storage"
        d.mkdir(parents=True, exist_ok=True)
        return d

    @property
    def is_prod(self) -> bool:
        return self.env.lower() == "prod"

    @property
    def cookie_samesite(self) -> str:
        site = (self.session_cookie_samesite or "lax").lower()
        return site if site in ("lax", "strict", "none") else "lax"

    @property
    def cookie_secure(self) -> bool:
        # SameSite=None is ignored by browsers unless the cookie is Secure.
        return self.session_cookie_secure or self.cookie_samesite == "none"

    @property
    def ffmpeg(self) -> str:
        return _discover_binary(self.ffmpeg_path, "ffmpeg")

    @property
    def ffprobe(self) -> str:
        return _discover_binary(self.ffprobe_path, "ffprobe")

    @property
    def music_path(self) -> Path:
        p = Path(self.music_dir)
        if not p.is_absolute():
            p = BASE_DIR / p
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def font(self) -> str:
        if Path(self.font_file).exists():
            return self.font_file
        for cand in (
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
            "/System/Library/Fonts/Helvetica.ttc",
        ):
            if Path(cand).exists():
                return cand
        return self.font_file


@lru_cache
def get_settings() -> Settings:
    s = Settings()
    if s.is_prod and s.secret_key.startswith("change-me"):
        raise RuntimeError("SECRET_KEY must be set in production")
    if s.is_prod and s.debug:
        raise RuntimeError("DEBUG must be 0 in production")
    if not s.token_encryption_key:
        # Dev convenience: derive a stable key so restarts can still decrypt.
        from cryptography.fernet import Fernet

        s.token_encryption_key = Fernet.generate_key().decode()
        if not s.is_prod:
            print("[config] TOKEN_ENCRYPTION_KEY missing — using ephemeral dev key.")
    return s


settings = get_settings()
