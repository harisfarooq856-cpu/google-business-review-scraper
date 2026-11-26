import os
import sys
import time
import hmac
import socket
import ipaddress
from urllib.parse import urlparse
from collections import defaultdict, deque

# Ensure local libs directory is in LD_LIBRARY_PATH for Playwright Chromium
libs_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'libs')
if os.path.exists(libs_dir):
    os.environ['LD_LIBRARY_PATH'] = f"{libs_dir}:{os.environ.get('LD_LIBRARY_PATH', '')}"

if os.getenv('PLAYWRIGHT_BROWSERS_PATH'):
    os.environ['PLAYWRIGHT_BROWSERS_PATH'] = os.getenv('PLAYWRIGHT_BROWSERS_PATH')
elif os.path.isdir('/home/inceptial/.cache/ms-playwright'):
    os.environ['PLAYWRIGHT_BROWSERS_PATH'] = '/home/inceptial/.cache/ms-playwright'

import asyncio
import httpx
from fastapi import FastAPI, Header, HTTPException, BackgroundTasks, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, field_validator
from typing import Optional

from config import settings
from scraper_engine import extract_reviews
from external_scraper import extract_external_reviews

# Disable public Swagger / OpenAPI / ReDoc schemas to prevent endpoint enumeration
app = FastAPI(
    title=settings.PROJECT_NAME,
    version=settings.VERSION,
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)

# Simple in-memory sliding-window rate limiter per client IP
_rate_buckets = defaultdict(deque)

def _get_client_ip(request: Request) -> str:
    xff = request.headers.get("x-forwarded-for", "")
    if xff:
        return xff.split(",")[0].strip()
    return request.client.host if request.client else "unknown"

@app.middleware("http")
async def security_headers_and_rate_limit(request: Request, call_next):
    ip = _get_client_ip(request)
    now = time.time()
    bucket = _rate_buckets[ip]
    while bucket and (now - bucket[0]) > 60.0:
        bucket.popleft()
    if len(bucket) >= settings.RATE_LIMIT_PER_MIN:
        return JSONResponse(
            status_code=429,
            content={"detail": "Rate limit exceeded. Please try again shortly."},
            headers={
                "X-Content-Type-Options": "nosniff",
                "X-Frame-Options": "DENY",
                "X-Robots-Tag": "noindex, nofollow",
                "Cache-Control": "no-store",
            },
        )
    bucket.append(now)

    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response

def _validate_public_webhook_url(url: str) -> str:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("Invalid webhook_url scheme or hostname.")
    host = parsed.hostname.lower()
    if host in ("localhost", "127.0.0.1", "::1", "0.0.0.0") or host.endswith(".local") or host.endswith(".internal"):
        raise ValueError("Private/local webhook URLs are not permitted.")
    try:
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80))
        for info in infos:
            ip_obj = ipaddress.ip_address(info[4][0])
            if ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_link_local or ip_obj.is_reserved or ip_obj.is_multicast:
                raise ValueError("Webhook URL resolves to a restricted internal IP.")
    except socket.gaierror:
        raise ValueError("Webhook hostname could not be resolved.")
    return url

def _validate_maps_url(url: str) -> str:
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.hostname:
        raise ValueError("maps_url must be a valid HTTPS Google Maps URL.")
    host = parsed.hostname.lower()
    allowed_hosts = ("google.com", "www.google.com", "maps.google.com", "goo.gl", "maps.app.goo.gl")
    if not (host in allowed_hosts or host.endswith(".google.com")):
        raise ValueError("maps_url must point to a Google Maps domain.")
    return url

# Request Models
class ScrapeJobRequest(BaseModel):
    place_id: int
    maps_url: str
    webhook_url: str
    webhook_secret: str
    max_reviews: Optional[int] = 1000
    sort_by: Optional[str] = "newest"
    serpapi_key: Optional[str] = None
    data_id: Optional[str] = None

    @field_validator("webhook_url")
    @classmethod
    def check_webhook(cls, v: str) -> str:
        return _validate_public_webhook_url(v)

    @field_validator("maps_url")
    @classmethod
    def check_maps(cls, v: str) -> str:
        return _validate_maps_url(v)

    @field_validator("max_reviews")
    @classmethod
    def check_max_reviews(cls, v: Optional[int]) -> int:
        if v is None or v < 1:
            return 100
        return min(int(v), 2000)

# Constant-time API Key Dependency
def verify_api_key(x_gbr_api_key: Optional[str] = Header(None)):
    expected = (settings.API_SECRET_KEY or "").strip()
    if not expected:
        raise HTTPException(status_code=503, detail="Scraper API secret not configured on server.")
    if not x_gbr_api_key or not hmac.compare_digest(x_gbr_api_key.strip(), expected):
        raise HTTPException(status_code=401, detail="Unauthorized.")
    return True

# Concurrency limiter: max 2 active scraping jobs concurrently
SCRAPE_SEMAPHORE = asyncio.Semaphore(2)

async def run_scrape_and_notify(job: ScrapeJobRequest):
    """
    Background worker that runs Google review harvester and notifies WordPress via Webhook.
    Guarded by SCRAPE_SEMAPHORE to ensure server stability.
    """
    print(f"[GBR-Scraper] Queueing background job for place #{job.place_id}", flush=True)
    async with SCRAPE_SEMAPHORE:
        print(f"[GBR-Scraper] Acquired concurrency slot. Starting scrape for place #{job.place_id}", flush=True)
        try:
            reviews = await extract_reviews(
                maps_url=job.maps_url,
                max_reviews=job.max_reviews or 1000,
                sort_by=job.sort_by or "newest",
                serpapi_key=job.serpapi_key,
                data_id=job.data_id,
            )
            print(f"[GBR-Scraper] Extracted {len(reviews)} reviews. Dispatching webhook...", flush=True)

            payload = {
                "place_id": job.place_id,
                "reviews_count": len(reviews),
                "reviews": reviews,
                "status": "completed",
            }

            async with httpx.AsyncClient(timeout=30.0, verify=True, follow_redirects=False) as client:
                resp = await client.post(
                    job.webhook_url,
                    json=payload,
                    headers={
                        "Content-Type": "application/json",
                        "X-GBR-Webhook-Secret": job.webhook_secret,
                    },
                )
                print(f"[GBR-Scraper] Webhook response: {resp.status_code}", flush=True)

        except Exception as e:
            print(f"[GBR-Scraper] Error during scrape: {e}", flush=True)
            try:
                async with httpx.AsyncClient(timeout=15.0, verify=True, follow_redirects=False) as client:
                    await client.post(
                        job.webhook_url,
                        json={
                            "place_id": job.place_id,
                            "status": "error",
                            "error_message": str(e),
                        },
                        headers={"X-GBR-Webhook-Secret": job.webhook_secret},
                    )
            except Exception:
                pass

@app.get("/health")
async def health_check():
    return {"status": "ok"}

@app.get("/api/v1/verify", dependencies=[Depends(verify_api_key)])
async def verify_auth():
    return {"status": "authenticated", "ok": True}

@app.post("/api/v1/scrape-reviews", dependencies=[Depends(verify_api_key)])
async def trigger_scrape_reviews(job: ScrapeJobRequest, background_tasks: BackgroundTasks):
    background_tasks.add_task(run_scrape_and_notify, job)
    return {
        "status": "queued",
        "message": f"Scraping job queued for place ID {job.place_id}",
        "place_id": job.place_id,
    }


class ExternalScrapeRequest(BaseModel):
    place_id: int
    target_url: str
    platform: Optional[str] = "auto"
    webhook_url: str
    webhook_secret: str
    max_reviews: Optional[int] = 200

    @field_validator("webhook_url")
    @classmethod
    def check_ext_webhook(cls, v: str) -> str:
        return _validate_public_webhook_url(v)

    @field_validator("target_url")
    @classmethod
    def check_ext_target(cls, v: str) -> str:
        parsed = urlparse(v)
        if parsed.scheme != "https" or not parsed.hostname:
            raise ValueError("target_url must be a valid public HTTPS URL.")
        return _validate_public_webhook_url(v)

    @field_validator("max_reviews")
    @classmethod
    def check_ext_max(cls, v: Optional[int]) -> int:
        if v is None or v < 1:
            return 100
        return min(int(v), 500)


async def run_external_scrape_and_notify(job: ExternalScrapeRequest):
    print(f"[GBR-External] Queueing {job.platform} scrape for place #{job.place_id}", flush=True)
    async with SCRAPE_SEMAPHORE:
        try:
            result = await extract_external_reviews(
                target_url=job.target_url,
                platform=job.platform,
                max_reviews=job.max_reviews or 200,
            )
            reviews = result.get("reviews", [])
            place_meta = result.get("place_meta", {})
            print(f"[GBR-External] Extracted {len(reviews)} reviews ({place_meta.get('platform')}). Dispatching webhook...", flush=True)

            payload = {
                "place_id": job.place_id,
                "reviews_count": len(reviews),
                "reviews": reviews,
                "place_meta": place_meta,
                "status": "completed",
            }
            async with httpx.AsyncClient(timeout=30.0, verify=True, follow_redirects=False) as client:
                resp = await client.post(
                    job.webhook_url,
                    json=payload,
                    headers={
                        "Content-Type": "application/json",
                        "X-GBR-Webhook-Secret": job.webhook_secret,
                    },
                )
                print(f"[GBR-External] Webhook response: {resp.status_code}", flush=True)
        except Exception as e:
            print(f"[GBR-External] Error during scrape: {e}", flush=True)
            try:
                async with httpx.AsyncClient(timeout=15.0, verify=True, follow_redirects=False) as client:
                    await client.post(
                        job.webhook_url,
                        json={
                            "place_id": job.place_id,
                            "status": "error",
                            "error_message": str(e),
                        },
                        headers={"X-GBR-Webhook-Secret": job.webhook_secret},
                    )
            except Exception:
                pass


@app.post("/api/v1/scrape-external", dependencies=[Depends(verify_api_key)])
async def trigger_external_scrape(job: ExternalScrapeRequest, background_tasks: BackgroundTasks):
    background_tasks.add_task(run_external_scrape_and_notify, job)
    return {
        "status": "queued",
        "message": f"External review scrape queued for place ID {job.place_id}",
        "place_id": job.place_id,
    }

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host=settings.HOST, port=settings.PORT)
