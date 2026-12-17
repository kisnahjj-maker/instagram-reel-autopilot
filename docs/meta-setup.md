# Meta app setup — Instagram Content Publishing

This is the part **you must do yourself** in Meta's developer console. The app
cannot bypass it: an Instagram **Professional (Business/Creator)** account, a
Meta developer app, and approved permissions are required.

## 0. Prerequisites

1. A Facebook account with a **Page** linked to your Instagram Professional
   account (Instagram → Settings → Accounts Center → connect, or
   Facebook Page settings → linked accounts).
2. The Instagram account must be **Business or Creator** (not personal).
   Switch via: Instagram app → Settings → Account type → Switch to professional.
3. Your app must be served over **HTTPS** in production (localhost is only
   usable for the OAuth redirect during development with a dev-mode app).

## 1. Create the app

1. Go to <https://developers.facebook.com/apps/> → **Create App**.
2. Type: **Business** (or "Other" → Consumer for testing).
3. Fill app name, contact email → Create App.
4. In the app dashboard → **Settings → Basic**: note the **App ID** and
   **App Secret** → these go into `.env` as `META_APP_ID` / `META_APP_SECRET`.

## 2. Add Facebook Login

1. Add product **Facebook Login → Set up**.
2. **Settings → Valid OAuth Redirect URIs**: add EXACTLY the value you will
   use in `META_REDIRECT_URI`, e.g.
   - dev: `http://127.0.0.1:8000/instagram/callback`
   - prod: `https://your-domain.com/instagram/callback`
3. **Client OAuth settings**:
   - Use Strict Mode for redirect URIs: **Yes**
   - Valid OAuth redirect URIs: as above
   - Allow "Login with the Facebook SDK": optional

## 3. Permissions (scopes)

The app requests these (configured in `.env` → `META_SCOPES`):

| Scope | Why |
|---|---|
| `instagram_business_content_publish` | create containers + publish Reels |
| `instagram_business_basic` | read basic IG profile (id, username) |
| `instagram_business_manage_insights` | reach/likes/comments/saves |
| `pages_show_list` | list the user's Pages |
| `pages_read_engagement` | read the Page → linked IG business account |

For **users other than the app admins/developers/testers**, these go through
**App Review → Permissions and Features → Request advanced access**. Prepare:

- a screen recording of the flow (connect → render → approve → publish)
- a description of how each permission is used
- note: publishing via automation is allowed for the account owner's own
  content — you are not automating engagement on other users.

Admins/developers/testers of the app get the permissions without review
(testers need the role added in App Roles), which is enough for personal use.

## 4. Switch app mode → Live

App dashboard → **App mode: Live**. A live app with a privacy policy URL and
data handling description is required before non-admin users can authorize it.

## 5. Verify the connection in the dashboard

1. Set `META_APP_ID`, `META_APP_SECRET`, `META_REDIRECT_URI` in `.env`.
2. Restart the app → **Instagram** page → **Connect Instagram**.
3. You are redirected to Facebook → approve permissions → redirected back.
4. The dashboard should show `@yourhandle`, page name, and
   **Token: Fernet-encrypted at rest** with an expiry date
   (long-lived user token ≈ 60 days; the app refreshes it automatically when
   fewer than 7 days remain).

## 6. Publishing flow reference (what the code does)

Official endpoints only — see
[Content Publishing API docs](https://developers.facebook.com/docs/instagram-api/guides/content-publishing):

```
1. POST /{ig-user-id}/media
     media_type=REELS, video_url=<public https url>, caption=...
     → { id: "<container-id>" }
2. GET  /{container-id}?fields=status_code,status      (poll every 5 s)
     FINISHED   → continue
     IN_PROGRESS→ keep polling (timeout 180 s)
     ERROR      → fail, clear container, safe retry later
     EXPIRED    → fail, clear container (containers die after 24 h)
3. POST /{ig-user-id}/media_publish  creation_id=<container-id>
     → { id: "<ig-media-id>" }   stored on the reel + publish_attempts
4. GET  /{media-id}/insights?metric=reach,likes,comments,shares,saved&period=lifetime
```

Every transition is appended to `publish_attempts.step_log`, and the unique
idempotency key guarantees a reel can never produce two posts.

## 7. Common errors

| Symptom | Fix |
|---|---|
| `error code 100` on OAuth | redirect URI mismatch — must match character-for-character |
| `no Pages found` | your Facebook account owns no Page; create one and link IG |
| `no-ig` | none of the Pages is linked to an IG **Professional** account |
| container `ERROR` | video URL unreachable/too large (>100 MB) or bad codec — check `PUBLIC_BASE_URL` is public HTTPS; H.264 + AAC, ≤100 MB (app renders ~1–4 MB) |
| container `EXPIRED` | processing took >24 h or retry came much later — just hit retry; a fresh container is created |
| permission denied on publish | app not Live, or user not admin/tester and permissions not reviewed |
| insights `400 unknown metric` | metric not supported for that media type — app already falls back per-metric |
