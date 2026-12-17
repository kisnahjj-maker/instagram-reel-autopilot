# Deployment (production)

Target shape: **HTTPS app** + **Postgres** + **S3/Cloudflare R2** for videos +
a public `PUBLIC_BASE_URL` that Meta's fetchers can reach.

## Environment

```ini
ENV=prod
DEBUG=0
SESSION_COOKIE_SECURE=1
SECRET_KEY=<long random>                 # python -c "import secrets;print(secrets.token_urlsafe(48))"
TOKEN_ENCRYPTION_KEY=<fernet key>        # python -c "from cryptography.fernet import Fernet;print(Fernet.generate_key().decode())"
DATABASE_URL=postgresql+psycopg://user:pass@host:5432/autopilot
PUBLIC_BASE_URL=https://your-domain.com
STORAGE_BACKEND=s3
S3_ENDPOINT_URL=https://<account>.r2.cloudflarestorage.com   # or omit for AWS
S3_BUCKET=reel-videos
S3_ACCESS_KEY_ID=...
S3_SECRET_ACCESS_KEY=...
VIDEO_URL_TTL_SECONDS=604800
META_APP_ID=...
META_APP_SECRET=...
META_REDIRECT_URI=https://your-domain.com/instagram/callback
```

## Option A — Fly.io

```bash
fly launch            # accept defaults, don't deploy yet
fly postgres create   # attach as DATABASE_URL
fly secrets set SECRET_KEY=... TOKEN_ENCRYPTION_KEY=... META_APP_ID=... \
      META_APP_SECRET=... S3_ACCESS_KEY_ID=... S3_SECRET_ACCESS_KEY=... \
      PUBLIC_BASE_URL=https://<app>.fly.dev
fly deploy
```

> Use a real custom domain (`fly certs add yourdomain.com`) — Meta OAuth and
> video fetching both work much better with a stable domain than a platform
> hostname you might change.

## Option B — Render

1. New → Web Service → connect repo; build `pip install -r requirements.txt`,
   start `uvicorn app.main:app --host 0.0.0.0 --port $PORT`.
2. New → Postgres → internal URL → `DATABASE_URL`.
3. Environment → add all secrets above.
4. Health check path: `/healthz`.
5. Deploy → set custom domain → HTTPS (automatic).

## Option C — Docker anywhere

```bash
docker compose up -d --build     # app + postgres, seeded
```

`docker-compose.yml` reads `.env` for every secret. Put a reverse proxy
(Caddy/nginx/traefik) in front for TLS, or use the platform's TLS.

## Cloudflare R2 bucket setup

1. R2 → Create bucket (e.g. `reel-videos`), region auto.
2. Manage R2 API tokens → create token with **Object Read & Write** on that
   bucket → put the values in `.env`.
3. No public access needed on the bucket: the app generates **presigned GET**
   URLs (`VIDEO_URL_TTL_SECONDS`, default 7 days) that Meta's fetcher uses
   during publish.
4. Optional custom domain in front of the bucket is NOT required for v1.

## Post-deploy smoke test

```bash
curl -s https://your-domain.com/healthz          # {"status":"ok"}
# log in → render a reel → download its video URL → confirm 200 over https
# connect Instagram → approve ONE test reel → verify exactly one post
# flip the kill switch → confirm approve is blocked → flip back
```

## Backups

- **Postgres**: `pg_dump "$DATABASE_URL" > backup-$(date +%F).sql` daily
  (cron or platform automated backups). This contains users, briefs, reels,
  attempts, and the *encrypted* tokens — keep it private.
- **R2/S3**: enable versioning or a lifecycle rule; renders are reproducible,
  but captions/attempts live only in the DB.
- **SQLite dev**: copy `storage/app.db` while the app is stopped.

## Scaling notes

- Rendering is CPU-bound: one ffmpeg per job; on small instances keep
  concurrent renders low (rate limit defaults: 10/min/user helps).
- BackgroundTasks runs in-process: for >1 worker, move jobs to RQ/Celery
  (TODO in code) — publishing idempotency already protects against double-post
  across workers.
