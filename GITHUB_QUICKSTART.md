# 🚀 GitHub + Render deploy — 10 minute me live (phone-accessible website)

Is folder me **git repo already initialized aur committed** hai — bas push
karna hai. Neeche ke steps follow karo.

---

## Step 1 — GitHub pe naya repository banao (browser, 1 min)

1. <https://github.com/new> kholo
2. Repository name: `instagram-reel-autopilot`
3. **Private** select karo (recommended)
4. **Create repository** — mat kuchh aur mat add karo (README/ignore mat choose karo)

## Step 2 — Zip extract + push (PC/laptop terminal, 2 min)

```bash
# zip ko extract karo, phir:
cd instagram-reel-autopilot

git remote add origin https://github.com/<TUMHARA-USERNAME>/instagram-reel-autopilot.git
git branch -M main
git push -u origin main
```

Push password maange to **Personal Access Token** use karo
(GitHub → Settings → Developer settings → Personal access tokens → Tokens (classic)
→ Generate → `repo` scope tick → copy token). Password me token paste karo.

> **Git nahi hai PC pe?** GitHub Desktop app install karo → File → Clone
> repository ki jagah: is folder ko "Add existing repository" se add → Publish.

## Step 3 — Render pe Web Service banao (5 min)

1. <https://render.com> → **New** → **Web Service** → GitHub repo connect
2. Settings:
   | Field | Value |
   |---|---|
   | Name | `reel-autopilot` |
   | Runtime | Python |
   | Build Command | `pip install -r requirements.txt` |
   | Start Command | `uvicorn app.main:app --host 0.0.0.0 --port $PORT` |
   | Health Check Path | `/healthz` |
3. **Create Web Service** — abhi mat deploy karo, pehle env vars daalo.

## Step 4 — Postgres + Environment variables

1. Render → **New** → **PostgreSQL** (Free plan) → banao → **Internal Database URL** copy karo.
2. Web Service → **Environment** tab → ye saare variables add karo:

```ini
ENV=prod
DEBUG=0
SESSION_COOKIE_SECURE=1
DATABASE_URL=<wo Internal Database URL jo copy ki>
PUBLIC_BASE_URL=https://reel-autopilot-xxxx.onrender.com   # apne service ka URL
SECRET_KEY=<paste karo: python3 -c "import secrets;print(secrets.token_urlsafe(48))">
TOKEN_ENCRYPTION_KEY=<paste karo: python3 -c "from cryptography.fernet import Fernet;print(Fernet.generate_key().decode())">
META_APP_ID=<baad me - abhi chhod sakte ho>
META_APP_SECRET=<baad me>
META_REDIRECT_URI=https://reel-autopilot-xxxx.onrender.com/instagram/callback
GRAPH_API_VERSION=v21.0
AUTO_PUBLISH_DEFAULT=0
KILL_SWITCH_DEFAULT=0
```

3. **Save Changes** → service auto-deploy hogi.

## Step 4b — Seed demo data (1 min)

Render dashboard → **Shell** tab (ya Logs me `Open in Shell`):

```bash
python -m app.seed
```

## Step 5 — Smoke test

Browser me `https://reel-autopilot-xxxx.onrender.com` kholo:
- `/healthz` → `{"status":"ok"}`
- login: `demo@autopilot.local` / `demo12345`
- ek brief banao → **Render Reel** → video ready?

## Step 6 — Meta app connect (docs/meta-setup.md)

1. Facebook developers pe app banao (docs/meta-setup.md)
2. Redirect URI me **exactly** daalo:
   `https://reel-autopilot-xxxx.onrender.com/instagram/callback`
3. `.env` ke jagah Render → Environment me `META_APP_ID` / `META_APP_SECRET` update karo
4. Instagram page → **Connect Instagram**

## Step 7 — Phone pe "app" banalo (30 sec)

1. Phone Chrome me apna Render URL kholo
2. Menu ⋮ → **Add to Home screen** → Add
3. Home screen pe 🎬 icon — poori app, full-screen

---

## ⚠️ Yaad rakhna

- `.env` kabhi commit mat karo (gitignore me hai — me verify kar chuka hoon)
- Kill switch dashboard pe test karo: ON → approve blocked; OFF → wapas
- Pehle 2–3 hafte **manual approve se hi post karo**
- Music sirf royalty-free `assets/music/` me daalo
- Backups: Render Postgres automatic backups check karo (Free plan limited hai —
  `pg_dump` cron bhi add kar sakte ho)
