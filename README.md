# 🕷️ Google Maps Review Scraper Microservice Engine

A high-performance, asynchronous headless review extraction engine designed to harvest verified Google Business Profile customer reviews and owner responses via **Playwright Chromium** and stream them to WordPress webhooks or client applications.

---

## ⚡ Architecture & How It Works

1. **FastAPI Daemon (`server.py`):**
   * Listens on internal port `8780` (or configured host/port).
   * Authenticates requests via `X-API-Key` or bearer tokens.
   * Endpoints:
     * `POST /scrape-reviews`: Dispatches async extraction task.
     * `GET /health`: Health status and memory check.
2. **Scraper Core Engine (`scraper_engine.py`):**
   * Automated headless Chromium navigation to target Google Maps listings.
   * Auto-bypasses Google regional consent / GDPR dialogs.
   * Navigates into the Reviews tab and performs incremental DOM scroll harvesting to bypass virtualized feed limits.
   * Extracts reviewer names, avatars, star ratings, review timestamps, full text, and business owner responses.
   * Transmits harvested reviews directly to WordPress via authenticated webhook (`/wp-json/gbr/v1/import-reviews`).
3. **Supervisor Daemon (`daemon_start.py`):**
   * Background process runner ensuring the FastAPI service stays active 24/7.

---

## 🚀 Installation & Setup

### 1. Requirements
* Python 3.9+
* Playwright

### 2. Environment Setup
```bash
git clone https://github.com/harisfarooq856-cpu/gbr-review-scraper.git
cd gbr-review-scraper

python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
playwright install chromium
```

### 3. Start the Daemon
```bash
# Foreground / Dev mode:
python server.py

# Or run in persistent background mode:
python daemon_start.py
```

---

## 📡 API Usage

### Health Check
```bash
curl http://127.0.0.1:8780/health
```

### Trigger Review Sync
```bash
curl -X POST http://127.0.0.1:8780/scrape-reviews \
  -H "Content-Type: application/json" \
  -H "X-API-Key: your_scraper_secret" \
  -d '{
    "maps_url": "https://maps.google.com/?cid=1234567890",
    "webhook_url": "https://yoursite.com/wp-json/gbr/v1/import-reviews",
    "webhook_secret": "your_webhook_secret",
    "max_reviews": 250,
    "place_db_id": 1
  }'
```

---

## 📁 Repository Structure

```text
gbr-review-scraper/
├── server.py              # FastAPI HTTP daemon (port 8780)
├── scraper_engine.py      # Playwright async DOM harvesting engine
├── config.py              # Environment configuration & settings
├── daemon_start.py        # Process supervisor and daemon launcher
├── run_service.sh         # Linux systemd/shell service helper
├── run_app.py             # CLI runner
├── requirements.txt       # Python dependencies (fastapi, uvicorn, playwright, httpx)
└── README.md
```

---

## 🔒 License
Proprietary / Private - Inceptial Systems. All rights reserved.
