# 🎬 Instagram Reel Autopilot

Self-hosted admin dashboard: enter a product brief → generate a 15–30 s vertical
Reel (1080×1920) with ffmpeg → get a caption + hashtags → **explicitly approve**
→ publish via the official **Instagram Content Publishing API** → track reach,
likes, comments, saves.

> **Auto-posting is OFF by default.** Nothing is ever published without a
> per-post *Approve & Publish* click (or a pre-approved brief with auto mode
> deliberately enabled). A global kill switch blocks all publishing instantly.

---

## Architecture

```
Browser (Jinja2 + HTMX, httpOnly session cookie, CSRF, rate limits)
   │
   ▼
FastAPI ── SQLAlchemy (SQLite dev / Postgres prod)
   │
   ├── BackgroundTasks jobs ── ffmpeg render pipeline (4 templates)
   │                       └── publish pipeline (container → poll → publish)
   │
   ├── Storage adapter ── local + HMAC-signed URLs (dev)
   │                  └── S3 / Cloudflare R2 presigned URLs (prod)
   │
   └── Meta Graph API (official endpoints only, versioned via GRAPH_API_VERSION)
         ├── OAuth  → long-lived token (Fernet-encrypted at rest, auto-refresh)
         ├── POST /{ig-user-id}/media (REELS) → poll status → media_publish
         └── GET /{media-id}/insights → snapshots → dashboard chart
```

**Key invariants**

| Rule | Enforcement |
|---|---|
| No public routes | App-level dependency: every route resolves the session; unauthenticated → login redirect. Exceptions: `/healthz` (no data) and `/media/*` (HMAC-signed expiring capability URLs required — Meta's crawlers have no cookies) |
| No plaintext tokens | Meta tokens stored only as Fernet ciphertext (`TOKEN_ENCRYPTION_KEY`) |
| No localhost publish | `assert_public_video_url()` rejects non-HTTPS / localhost hosts **before** any Meta API call |
| No double-post | One `publish_attempts` row per reel (unique idempotency key); retries resume, never re-create |
| No auto-post by default | `auto_publish=0` default + global kill switch + per-reel manual approval |
| CSRF | Double-submit cookie bound to the session; enforced for every state-changing request |
| Rate limits | Per-IP global, stricter on auth/render/publish (in-memory; Redis TODO for multi-worker) |

## Quick start (local dev)

```bash
# 0. Requirements: Python 3.11+, ffmpeg + ffprobe on PATH
#    (macOS: brew install ffmpeg · Ubuntu: sudo apt install ffmpeg)

python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env
# edit .env: set SECRET_KEY and TOKEN_ENCRYPTION_KEY (commands in comments)

python -m app.seed          # demo user + 3 sample briefs
make dev                    # uvicorn on http://127.0.0.1:8000
# or: python -m uvicorn app.main:app --reload
```

Open http://127.0.0.1:8000 and log in with the seed account:

```
email:    demo@autopilot.local
password: demo12345
```

**Docker:** `docker compose up --build` (Postgres + app, auto-seeded, port 8000).

### One-command boot (and after a sandbox/VM recycle)

```bash
./scripts/bootstrap.sh --run        # or: make live
```

`scripts/bootstrap.sh` is idempotent: it creates `.venv`, installs the pinned
requirements, falls back to a pip-installed static ffmpeg + `bin/ffprobe` when no
system ffmpeg exists, writes a `.env` with freshly generated `SECRET_KEY` /
`TOKEN_ENCRYPTION_KEY` if one is missing, seeds demo data and starts uvicorn on
`0.0.0.0:8000`. For a hosted/embedded preview, pass the public host:

```bash
PREVIEW_HOST=https://your-preview-host ./scripts/bootstrap.sh --run
```

That also sets `PUBLIC_BASE_URL`, `ALLOWED_HOSTS`, `META_REDIRECT_URI`,
`SESSION_COOKIE_SAMESITE=none` and `FRAME_ANCESTORS` (see below). `bin/ffprobe`
is generated from the tracked `scripts/ffprobe_shim.py`.

### No ffmpeg binary? (containers / sandboxes without apt)

`app/config.py` resolves the render tools in this order:
`FFMPEG_PATH`/`FFPROBE_PATH` → `PATH` → `./bin/ffmpeg`, `./bin/ffprobe` → `static-ffmpeg`.
So a pip-installed static build is enough:

```bash
pip install imageio-ffmpeg           # ships a static ffmpeg binary
ln -s "$(python -c 'import imageio_ffmpeg as f;print(f.get_ffmpeg_exe())')" bin/ffmpeg
```

`bin/` is gitignored (machine-local). If your environment cannot provide
`ffprobe`, keep a shim at `bin/ffprobe` that answers the one call
`render.probe_video()` makes (`-of json` with `streams[0].width|height` and
`format.duration`) — a hosted preview is fine with that, production should use
a real ffprobe.

### Embedding the app in an iframe (hosted preview)

Sessions are `SameSite=Lax` and `X-Frame-Options: DENY` by default. To run the
dashboard inside a cross-site frame, set in `.env`:

```ini
SESSION_COOKIE_SAMESITE=none    # Secure is forced on automatically
SESSION_COOKIE_SECURE=1
FRAME_ANCESTORS=https://embed.example.com   # CSP frame-ancestors source list
PUBLIC_BASE_URL=https://your-preview-host   # signed /media URLs Meta must reach
```

Leave `FRAME_ANCESTORS=deny` for production — publishing requires the video URL
to be public HTTPS, not an ephemeral preview host.

### Make targets

| Command | What it does |
|---|---|
| `make dev` | Run the dev server |
| `make live` | Bootstrap everything (venv, deps, ffmpeg fallback, .env, seed) then serve |
| `make test` | Full pytest suite (auth, uploads, render, publish, idempotency) |
| `make seed` | Seed demo user + briefs |
| `make lint` | ruff lint (if installed) |

## Day-to-day flow

1. **New brief** → title, description, price, CTA, template
   (`bold | spotlight | countdown | beforeafter`), duration 15–30 s, optional
   product image (jpg/png/webp, ≤10 MB, ≥200×200), optional music.
2. **Render Reel** → background job; the draft page auto-refreshes until the
   MP4 is ready (verified 1080×1920, correct duration).
3. **Edit caption** → deterministic template generator (pluggable for an LLM
   later), ≤2200 chars, ≤30 hashtags.
4. **Approve & Publish** → only when you click it (and the kill switch is off):
   create REELS media container → poll `status_code` until `FINISHED`
   (`IN_PROGRESS` waits; `ERROR`/`EXPIRED` fail safely with retry) →
   `media_publish` → every step logged on the attempt.
5. **Analytics** → Refresh insights pulls `reach, likes, comments, shares,
   saved` per published media; server-rendered SVG chart.

## Meta app configuration

Full walkthrough: **[docs/meta-setup.md](docs/meta-setup.md)** — creating the
app, adding Facebook Login, whitelisting the redirect URI, permissions
(`instagram_business_content_publish`, `instagram_business_basic`,
`instagram_business_manage_insights`, `pages_show_list`,
`pages_read_engagement`), switching the app to live mode, and what permission
review requires.

Your `.env` must contain:

```ini
META_APP_ID=...
META_APP_SECRET=...
META_REDIRECT_URI=https://your-domain.com/instagram/callback   # exact match
GRAPH_API_VERSION=v21.0        # bump to the current version from Meta's changelog
```

**Note:** the Graph API version is configurable on purpose — Meta retires
versions ~yearly. Check
[the changelog](https://developers.facebook.com/docs/graph-api/changelog/)
and update `GRAPH_API_VERSION` when yours is deprecated.

## Deployment (production)

See **[docs/deployment.md](docs/deployment.md)** for Fly.io/Render + R2
recipes. Non-negotiables:

- `ENV=prod`, `DEBUG=0`, `SESSION_COOKIE_SECURE=1`, real `SECRET_KEY`
- `PUBLIC_BASE_URL=https://your-domain.com` (HTTPS, never localhost)
- `STORAGE_BACKEND=s3` with an R2/S3 bucket → presigned GET URLs for Meta
- Postgres: `DATABASE_URL=postgresql+psycopg://...`
- Put the app behind HTTPS (the platform's proxy or Caddy/nginx)
- Back up the database on a schedule (SQLite: copy file; Postgres: `pg_dump`)

## Tests

```bash
make test          # 37 tests, ~35 s (includes real ffmpeg encodes)
```

| Suite | Covers |
|---|---|
| `tests/test_auth.py` | signup/login/logout, httpOnly session, CSRF rejection, rate limit 429, per-user isolation |
| `tests/test_uploads.py` | MIME/size/dimension/corrupt-file rejection, XSS escaping, duration clamping |
| `tests/test_render.py` | real ffmpeg: file exists, 1080×1920, 15 s ±2, thumbnails, full dashboard e2e |
| `tests/test_publish.py` | mocked Meta: container→poll→publish, kill switch (zero API calls), ERROR/EXPIVED/timeout, localhost guard |
| `tests/test_idempotency.py` | retries never double-post, single attempt row, full step audit trail |
| `tests/test_captions.py` | deterministic output, IG limits, theme hashtags |

## Security notes

- Passwords: bcrypt (12 rounds). *passlib is not used — it is broken on
  Python 3.13 (`crypt` module removed).*
- Sessions: random 256-bit token, only its SHA-256 hash stored; sliding expiry.
- Uploads: MIME sniffed + fully decoded by Pillow (rejects polyglots), re-encoded
  to strip EXIF, stored under a server-generated UUID name.
- SSRF: v1 has **no** URL-fetch feature. Any future “image from URL” must go
  through the planned `services/ssrf_guard.py` (domain allowlist + private IP
  blocklist) — do not add URL fetching without it.
- Music: only files you place in `assets/music/` (royalty-free or Meta Sound
  Collection). The app never downloads audio.

## Project layout

```
app/
├── main.py            # app factory, middleware (rate limit, CSRF, cookie), handlers
├── config.py          # pydantic-settings, all secrets from env/.env
├── db.py models.py    # SQLAlchemy 2.0
├── security.py        # bcrypt, sessions, CSRF, HMAC media URLs
├── deps.py            # current_user / require_user
├── rate_limit.py      # in-memory sliding window
├── seed.py            # demo data
├── routers/           # auth · briefs · drafts · instagram · analytics · pages · media
├── services/          # render · publisher · meta · captions · storage · crypto
│                      #   insights · jobs · validators
├── templates/         # Jinja2 (server-rendered, HTMX polling)
└── static/            # app.css · app.js · htmx (vendored, no CDN)
tests/                 # pytest suites listed above
docs/                  # meta-setup · deployment · pre-launch-checklist
assets/music/          # drop royalty-free .mp3/.wav here
storage/               # dev file storage (gitignored)
```

## TODO (v1 → later)

- [ ] AI-generated footage / LLM captions (pluggable `CaptionsProvider` ready)
- [ ] Multi-account management
- [ ] Auto-DM, comment automation, competitor scraping — **out of scope**:
      platform-policy risk, needs separate review
- [ ] Redis-backed rate limiter + RQ/Celery worker for multi-process deploys
- [ ] `services/ssrf_guard.py` before adding any URL-fetch feature
- [ ] Webhook-based insights (polling works but webhooks are cheaper)

## License / responsibility

You are responsible for complying with
[Meta's platform terms](https://developers.facebook.com/terms/) and Instagram's
community guidelines. Keep auto-posting off until the system has been stable
for 2–3 weeks; blind auto-posting can get accounts flagged.
