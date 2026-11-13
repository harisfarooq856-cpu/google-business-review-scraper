import os
import sys

# Ensure local libs directory is in LD_LIBRARY_PATH for Playwright Chromium
libs_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'libs')
if os.path.exists(libs_dir):
    os.environ['LD_LIBRARY_PATH'] = f"{libs_dir}:{os.environ.get('LD_LIBRARY_PATH', '')}"
os.environ['PLAYWRIGHT_BROWSERS_PATH'] = '/home/inceptial/.cache/ms-playwright'

import asyncio
import httpx
from fastapi import FastAPI, Header, HTTPException, BackgroundTasks, Depends
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, HttpUrl
from typing import Optional, List, Dict, Any

from config import settings
from scraper_engine import extract_reviews

app = FastAPI(
    title=settings.PROJECT_NAME,
    version=settings.VERSION,
    description="Secure Google Business Reviews Scraping Microservice for WordPress."
)

# CORS Middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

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

# API Key Dependency
def verify_api_key(x_gbr_api_key: Optional[str] = Header(None)):
    if not x_gbr_api_key or x_gbr_api_key != settings.API_SECRET_KEY:
        raise HTTPException(
            status_code=401,
            detail="Unauthorized: Invalid or missing X-GBR-API-Key header"
        )
    return x_gbr_api_key

# Concurrency limiter: max 2 active Playwright scraping browsers concurrently
SCRAPE_SEMAPHORE = asyncio.Semaphore(2)

async def run_scrape_and_notify(job: ScrapeJobRequest):
    """
    Background worker that runs Google review harvester and notifies WordPress via Webhook.
    Guarded by SCRAPE_SEMAPHORE to ensure server stability.
    """
    print(f"[GBR-Scraper] Queueing background job for place #{job.place_id} ({job.maps_url})", flush=True)
    async with SCRAPE_SEMAPHORE:
        print(f"[GBR-Scraper] Acquired concurrency slot. Starting scrape for place #{job.place_id}", flush=True)
        try:
            reviews = await extract_reviews(
                maps_url=job.maps_url,
                max_reviews=job.max_reviews or 1000,
                sort_by=job.sort_by or "newest",
                serpapi_key=job.serpapi_key,
                data_id=job.data_id
            )
            print(f"[GBR-Scraper] Successfully extracted {len(reviews)} reviews. Dispatching to WordPress webhook...", flush=True)
            
            payload = {
                "place_id": job.place_id,
                "reviews_count": len(reviews),
                "reviews": reviews,
                "status": "completed"
            }
            
            async with httpx.AsyncClient(timeout=30.0, verify=False) as client:
                resp = await client.post(
                    job.webhook_url,
                    json=payload,
                    headers={
                        "Content-Type": "application/json",
                        "X-GBR-Webhook-Secret": job.webhook_secret
                    }
                )
                print(f"[GBR-Scraper] Webhook response code: {resp.status_code}, response: {resp.text[:200]}", flush=True)
                
        except Exception as e:
            print(f"[GBR-Scraper] Error during background scrape execution: {e}", flush=True)
            try:
                # Send failure status to WordPress
                async with httpx.AsyncClient(timeout=15.0, verify=False) as client:
                    await client.post(
                        job.webhook_url,
                        json={
                            "place_id": job.place_id,
                            "status": "error",
                            "error_message": str(e)
                        },
                        headers={"X-GBR-Webhook-Secret": job.webhook_secret}
                    )
            except Exception:
                pass

@app.get("/health")
async def health_check():
    return {
        "status": "healthy",
        "service": settings.PROJECT_NAME,
        "version": settings.VERSION
    }

@app.post("/api/v1/scrape-reviews", dependencies=[Depends(verify_api_key)])
async def trigger_scrape_reviews(job: ScrapeJobRequest, background_tasks: BackgroundTasks):
    """
    Trigger Google Reviews scraping in the background. Responds immediately (< 20ms).
    """
    background_tasks.add_task(run_scrape_and_notify, job)
    return {
        "status": "queued",
        "message": f"Scraping job queued for place ID {job.place_id}",
        "place_id": job.place_id
    }

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host=settings.HOST, port=settings.PORT)
