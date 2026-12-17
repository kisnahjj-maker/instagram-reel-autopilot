# Pre-launch checklist

Tick every line before the first real post. Items map to hard constraints in
the README.

## Authentication & access control
- [ ] **Auth enabled** — anonymous request to `/dashboard` redirects to login
      (test: `curl -I https://your-domain.com/dashboard` → 403 → login)
- [ ] No route serves data without a session except `/healthz` (no data) and
      `/media/*` (HMAC-signed, expiring URLs)
- [ ] Session cookie flags: `HttpOnly`, `SameSite=Lax`, `Secure=1`
      (`SESSION_COOKIE_SECURE=1` in prod)
- [ ] CSRF enforced — POST without token returns 403 (tested)
- [ ] Rate limits set — login attempts return 429 after the configured cap
- [ ] Per-user isolation: a second account cannot see the first account's
      briefs/drafts (tested)
- [ ] Strong `SECRET_KEY` set (not the `.env.example` placeholder)

## Tokens
- [ ] **Tokens encrypted** — `TOKEN_ENCRYPTION_KEY` is a real Fernet key; the
      `instagram_connections.access_token_enc` column contains ciphertext only
- [ ] Key backed up separately from the DB (losing it = re-connect IG)
- [ ] Token refresh verified: expiry shown on the Instagram page; refresh
      triggers at <7 days remaining

## Video delivery
- [ ] **HTTPS video URL** — `PUBLIC_BASE_URL` is `https://…` and publicly
      reachable; `STORAGE_BACKEND=s3` (R2) presigned URL confirmed downloadable
      from an external network (curl from your phone, not localhost)
- [ ] No localhost/127.0.0.1/.local hosts in any publish request (the app
      hard-fails if it detects one — trigger it once to confirm the guard)

## Publishing safety
- [ ] **Kill switch tested** — flip ON → *Approve & Publish* returns
      `kill-switch-on`, publish_attempts records `blocked_kill_switch`,
      zero Meta API calls; flip back OFF
- [ ] **Idempotency tested** — approve a test reel, click approve again (or
      re-run the job): still exactly ONE Instagram post; single attempt row
- [ ] Auto-publish mode is **OFF** (`AUTO_PUBLISH_DEFAULT=0`, toggle shows OFF)
- [ ] Manual approve button is the only path used for the first 2–3 weeks
- [ ] Publish attempt log visible and recording steps on the draft page

## Meta configuration
- [ ] App is **Live** (or you are an admin/tester while validating)
- [ ] Redirect URI matches `META_REDIRECT_URI` character-for-character
- [ ] Scopes granted: `instagram_business_content_publish`,
      `instagram_business_basic`, `instagram_business_manage_insights`,
      `pages_show_list`, `pages_read_engagement`
- [ ] IG account is Professional (Business/Creator)
- [ ] `GRAPH_API_VERSION` is current (check Meta's changelog)
- [ ] One end-to-end test post published and deleted if unwanted
      (delete via IG app — the API's DELETE is for your own media)

## Content safety
- [ ] Music files in `assets/music/` are royalty-free or from Meta Sound
      Collection; if none, renders are silent (`-an`) — no copyrighted audio
- [ ] Captions ≤2200 chars, ≤30 hashtags (enforced in code)
- [ ] Product images you have rights to use

## Infrastructure
- [ ] **Rate limits set** in `.env` for your expected traffic
- [ ] **Backups configured** — scheduled `pg_dump` (or SQLite file copy) and
      verified restore once
- [ ] Logs monitored (uvicorn output / platform logs) for `Publish job` errors
- [ ] `.env` is git-ignored and never committed (check `git status`)
- [ ] HTTPS certificate valid; HSTS present (`ENV=prod` adds it)
- [ ] Disk space monitored for `storage/` if using local backend (dev only)

## First-week operating rules
- [ ] Post manually via approve for every Reel
- [ ] Review insights daily; pause if reach anomalies look like a flag
- [ ] Keep kill switch handy — know exactly where the button is
