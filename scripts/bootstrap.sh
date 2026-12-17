#!/usr/bin/env bash
# One-shot, idempotent bootstrap: venv -> deps -> local ffmpeg/ffprobe -> .env
# -> db seed. Safe to re-run after a sandbox recycle (nothing here is committed:
# .venv/, bin/, .env and storage/ are all gitignored by design).
#
#   ./scripts/bootstrap.sh              # build, then exit
#   ./scripts/bootstrap.sh --run        # build and start uvicorn on :8000
#   PREVIEW_HOST=https://host ./scripts/bootstrap.sh   # rewrite PUBLIC_BASE_URL
set -euo pipefail
cd "$(dirname "$0")/.."

PY=python3
RUN=0
[[ "${1:-}" == "--run" ]] && RUN=1

# 1. virtualenv + pinned deps ------------------------------------------------
if [[ ! -x .venv/bin/python ]]; then
  echo "==> creating .venv"
  $PY -m venv .venv
  .venv/bin/pip install -q --upgrade pip
fi
if ! .venv/bin/python -c "import fastapi, sqlalchemy, cryptography" >/dev/null 2>&1; then
  echo "==> installing requirements"
  .venv/bin/pip install -q -r requirements.txt
fi

# 2. ffmpeg + ffprobe --------------------------------------------------------
# config.py order: FFMPEG_PATH/FFPROBE_PATH -> PATH -> ./bin -> static-ffmpeg.
mkdir -p bin
if ! command -v ffmpeg >/dev/null 2>&1 && [[ ! -e bin/ffmpeg ]]; then
  echo "==> no ffmpeg on PATH, installing pip static build"
  .venv/bin/pip install -q imageio-ffmpeg
  FF=$(.venv/bin/python -c "from imageio_ffmpeg import get_ffmpeg_exe as g;print(g())")
  chmod +x "$FF"
  ln -sf "$FF" bin/ffmpeg
fi
if ! command -v ffprobe >/dev/null 2>&1 && [[ ! -e bin/ffprobe ]]; then
  echo "==> no ffprobe on PATH, installing scripts/ffprobe_shim.py -> bin/ffprobe"
  cp scripts/ffprobe_shim.py bin/ffprobe
  chmod +x bin/ffprobe
fi

# 3. .env -------------------------------------------------------------------
if [[ ! -f .env ]]; then
  echo "==> creating .env from .env.example"
  cp .env.example .env
  SK=$(.venv/bin/python -c "import secrets;print(secrets.token_urlsafe(32))")
  FK=$(.venv/bin/python -c "from cryptography.fernet import Fernet;print(Fernet.generate_key().decode())")
  sed -i "s|^SECRET_KEY=.*|SECRET_KEY=$SK|; s|^TOKEN_ENCRYPTION_KEY=.*|TOKEN_ENCRYPTION_KEY=$FK|" .env
fi
if [[ -n "${PREVIEW_HOST:-}" ]]; then
  HOST="${PREVIEW_HOST#https://}"; HOST="${HOST#http://}"; HOST="${HOST%%/*}"
  echo "==> pointing PUBLIC_BASE_URL at ${PREVIEW_HOST}"
  sed -i \
    -e "s|^PUBLIC_BASE_URL=.*|PUBLIC_BASE_URL=https://${HOST}|" \
    -e "s|^ALLOWED_HOSTS=.*|ALLOWED_HOSTS=127.0.0.1,localhost,${HOST}|" \
    -e "s|^META_REDIRECT_URI=.*|META_REDIRECT_URI=https://${HOST}/instagram/callback|" \
    -e "s|^SESSION_COOKIE_SECURE=.*|SESSION_COOKIE_SECURE=1|" \
    -e "s|^SESSION_COOKIE_SAMESITE=.*|SESSION_COOKIE_SAMESITE=none|" \
    -e "s|^FRAME_ANCESTORS=.*|FRAME_ANCESTORS=https://arena.ai https://*.arena.ai https://*.e2b.app *|" \
    .env
fi

# 4. database + demo data ---------------------------------------------------
echo "==> seeding (idempotent)"
.venv/bin/python -m app.seed

if [[ "$RUN" == "1" ]]; then
  echo "==> uvicorn on 0.0.0.0:8000"
  exec .venv/bin/python -m uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}" \
    --proxy-headers --forwarded-allow-ips '*'
fi
