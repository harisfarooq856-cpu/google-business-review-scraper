# Google Business Review Scraper — Agent & Hosting Deployment Guide

This guide is designed so any AI coding agent or developer can deploy this hardened FastAPI review scraper on **any hosting** (cPanel subdomain, Linux VPS, Docker, Railway, or Render) and connect it to the **Google Business Reviews Pro** WordPress plugin with zero risk to existing websites.

---

## 1. Architecture & Security Model

* **Framework**: Python 3.11 + FastAPI + Uvicorn (`server.py` + `scraper_engine.py` + `config.py`).
* **Authentication**: Constant-time `hmac.compare_digest` check on `X-GBR-API-Key` header against `GBR_SCRAPER_SECRET` loaded from `.env` (`chmod 600`).
* **Zero Public Exposure**:
  * `/docs`, `/redoc`, and `/openapi.json` are disabled (`404`).
  * CORS is closed (server-to-server PHP cURL only).
  * Per-IP sliding-window rate limiting (`RATE_LIMIT_PER_MIN`, default `25/min`).
  * SSRF protection blocks private/loopback/link-local `webhook_url` targets (`127.0.0.1`, `10.x`, `169.254.x`, `192.168.x`) and restricts `maps_url` strictly to HTTPS Google Maps domains.
  * Security headers enforced on all responses (`X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `X-Robots-Tag: noindex, nofollow`, `Cache-Control: no-store`).

---

## 2. Endpoints

| Method | Path | Auth Required | Purpose |
| :--- | :--- | :--- | :--- |
| `GET` | `/health` | No | Minimal liveness check (`{"status":"ok"}`) |
| `GET` | `/api/v1/verify` | `X-GBR-API-Key` | Used by WordPress **Test Scraper Connection** button (`{"status":"authenticated","ok":true}`) |
| `POST` | `/api/v1/scrape-reviews` | `X-GBR-API-Key` | Queues background review harvest & posts results to WordPress `webhook_url` |

---

## 3. Environment Configuration (`.env`)

Never hardcode secrets in code or commit `.env` to Git. Generate a fresh secret on the target server:

```bash
SECRET="gbr_live_$(openssl rand -hex 24)"
cat <<EOF > .env
HOST=127.0.0.1
PORT=8780
GBR_SCRAPER_SECRET=${SECRET}
RATE_LIMIT_PER_MIN=25
# Optional fallback SerpApi key (WordPress per-site key takes precedence):
# SERPAPI_KEY=
EOF
chmod 600 .env
```

---

## 4. Deployment Instructions by Hosting Type

### Option A: cPanel / CloudLinux Server (Isolated Subdomain — Zero Risk to Main Domain)
1. **Create an isolated subdomain** outside `public_html` (e.g., `scraper.yourdomain.com` → `/home/<user>/scraper.yourdomain.com`):
   ```bash
   uapi SubDomain addsubdomain domain=scraper rootdomain=yourdomain.com dir=scraper.yourdomain.com
   ```
2. **Install scraper outside `public_html`** in `/home/<user>/gbr-review-scraper`:
   ```bash
   /opt/alt/python311/bin/python3 -m venv /home/<user>/gbr-review-scraper/venv
   /home/<user>/gbr-review-scraper/venv/bin/pip install -r requirements.txt
   ```
3. **Create `.env` (`chmod 600`)** using Section 3.
4. **Create `/home/<user>/scraper.yourdomain.com/.htaccess`** (reverse proxy to `127.0.0.1:8780` with forced HTTPS):
   ```apache
   Options -Indexes
   <IfModule mod_rewrite.c>
       RewriteEngine On
       RewriteCond %{HTTPS} !=on
       RewriteRule ^ https://%{HTTP_HOST}%{REQUEST_URI} [L,R=301]
       RewriteRule (^|/)\. - [F,L]
       RewriteRule .* - [E=noabort:1,E=noconntimeout:1,E=Cache-Control:no-cache]
       RequestHeader set X-Forwarded-Proto "https"
       RequestHeader set X-Forwarded-Port "443"
       RewriteRule ^(.*)$ http://127.0.0.1:8780/$1 [P,L]
   </IfModule>
   ```
5. **Start Uvicorn daemon**:
   ```bash
   cd /home/<user>/gbr-review-scraper
   nohup ./venv/bin/python3 -m uvicorn server:app --host 127.0.0.1 --port 8780 --workers 1 >> service.log 2>&1 < /dev/null &
   ```

### Option B: Docker / Railway / Render / Coolify / VPS
1. Set environment variables on your host:
   * `HOST=0.0.0.0`
   * `PORT=8780` *(or platform-provided `$PORT`)*
   * `GBR_SCRAPER_SECRET=<48-char random secret>`
2. Build & run using the included `Dockerfile`:
   ```bash
   docker build -t gbr-scraper .
   docker run -d --name gbr-scraper --restart unless-stopped -p 8780:8780 --env-file .env gbr-scraper
   ```

---

## 5. Post-Deploy Security Verification Checklist

Run these 5 checks against your deployed HTTPS URL (`https://scraper.yourdomain.com`):

```bash
# 1. Health check (expect 200 {"status":"ok"})
curl -i https://scraper.yourdomain.com/health

# 2. Docs disabled (expect 404)
curl -o /dev/null -s -w "%{http_code}\n" https://scraper.yourdomain.com/docs

# 3. Unauthenticated verify rejected (expect 401)
curl -o /dev/null -s -w "%{http_code}\n" https://scraper.yourdomain.com/api/v1/verify

# 4. Authenticated verify succeeds (expect 200)
curl -H "X-GBR-API-Key: YOUR_SECRET" https://scraper.yourdomain.com/api/v1/verify

# 5. Main domain untouched (expect 200)
curl -o /dev/null -s -w "%{http_code}\n" https://yourdomain.com/
```

---

## 6. Connecting to WordPress (`google-business-reviews-pro`)

In WordPress → **Google Reviews → Settings** (or **Widget Studio → Engine & API**):
1. **Scraper API URL**: `https://scraper.yourdomain.com`
2. **Scraper API Key**: Paste the exact `GBR_SCRAPER_SECRET` from `.env`
3. **SerpApi Key**: Paste your SerpApi key from https://serpapi.com/manage-api-key
4. Click **Test Scraper Connection** → confirm green `Connection & API Key Verified!` → **Save Settings**.
