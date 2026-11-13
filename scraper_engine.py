import os
import sys
import asyncio
import re
import hashlib
import time
import httpx
from typing import List, Dict, Any, Optional
from playwright.async_api import async_playwright
from config import settings

async def extract_reviews_from_gmaps(
    maps_url: str,
    max_reviews: int = 150,
    sort_by: str = "newest"
) -> List[Dict[str, Any]]:
    """
    Extracts all reviews from a Google Maps listing via Playwright headless Chromium.
    Uses browser-side in-page extraction for maximum speed and DOM frame resilience.
    """
    reviews_list = []
    
    libs_dir = '/home/inceptial/gbr-review-scraper/libs'
    custom_env = os.environ.copy()
    custom_env['LD_LIBRARY_PATH'] = f"{libs_dir}:" + custom_env.get('LD_LIBRARY_PATH', '')
    custom_env['PLAYWRIGHT_BROWSERS_PATH'] = '/home/inceptial/.cache/ms-playwright'

    async with async_playwright() as p:
        browser = await p.chromium.launch(
            headless=settings.HEADLESS,
            env=custom_env,
            args=[
                '--no-sandbox',
                '--disable-setuid-sandbox',
                '--disable-dev-shm-usage',
                '--disable-gpu',
                '--disable-software-rasterizer',
                '--no-zygote',
                '--single-process',
            ]
        )
        context = await browser.new_context(
            user_agent=settings.USER_AGENT,
            locale="en-US",
            viewport={"width": 1280, "height": 900}
        )
        page = await context.new_page()
        
        try:
            print(f"[GBR-Scraper] Navigating to: {maps_url}", flush=True)
            await page.goto(maps_url, timeout=45000, wait_until="domcontentloaded")
            await page.wait_for_timeout(3500)
            
            # Dismiss consent banner if present
            try:
                consent_btn = page.locator('button[aria-label*="Accept all"], form[action*="consent"] button').first
                if await consent_btn.count() > 0:
                    await consent_btn.click(timeout=2000)
                    await page.wait_for_timeout(1500)
            except Exception:
                pass
            
            # Click on Reviews tab if present
            try:
                reviews_tab = page.locator('button[role="tab"][aria-label*="Reviews"], button[aria-label*="Reviews"], button:has-text("Reviews"), div[jsaction*="review"]').first
                if await reviews_tab.count() > 0:
                    await reviews_tab.click(timeout=3000)
                    await page.wait_for_timeout(2500)
            except Exception:
                pass
            
            # Incremental review harvesting loop
            # Captures cards into memory on every scroll step to bypass DOM virtualization limits
            scroll_selector = 'div.m6QErb.DxyBCb.kA9KIf.dS8AEf, div[role="main"] div.m6QErb, div[role="feed"], div.m6QErb[tabindex="-1"]'
            reviews_dict = {}
            stagnant_cycles = 0
            max_scroll_cycles = max(50, (max_reviews // 4) + 25)
            
            print(f"[GBR-Scraper] Starting incremental harvesting (target: {max_reviews} reviews)...", flush=True)
            
            for scroll_step in range(max_scroll_cycles):
                # 1. Click expand "More" buttons currently in the DOM
                try:
                    await page.evaluate('''() => {
                        const moreButtons = document.querySelectorAll('button.w8nwRe.kyuRq, button[aria-label="See more"], button:has-text("More")');
                        moreButtons.forEach(btn => { try { btn.click(); } catch(e) {} });
                    }''')
                except Exception:
                    pass
                
                # 2. Harvest all review cards currently mounted in the DOM (without owner reply)
                dom_batch = await page.evaluate('''() => {
                    const results = [];
                    const cards = document.querySelectorAll('div.jftiEf, div[data-review-id]');
                    cards.forEach(card => {
                        try {
                            const review_id = card.getAttribute('data-review-id') || '';
                            const authorEl = card.querySelector('div.d4r55, .WNx57d .TSUbDb, button.WEBJAf');
                            const author_name = authorEl ? authorEl.innerText.trim() : 'Anonymous';
                            
                            const photoEl = card.querySelector('img.NBa7we, img[src*="googleusercontent"]');
                            const author_photo = photoEl ? photoEl.src : '';
                            
                            let rating = 5;
                            const ratingEl = card.querySelector('span.kvMYJc, span[role="img"][aria-label*="star"], span[role="img"][aria-label*="Star"]');
                            if (ratingEl) {
                                const aria = ratingEl.getAttribute('aria-label') || '';
                                const m = aria.match(/([0-9]+(\\.[0-9]+)?)/);
                                if (m) {
                                    rating = Math.round(parseFloat(m[1]));
                                }
                            }
                            
                            const textEl = card.querySelector('span.wiI7pd, div.MyEned');
                            const review_text = textEl ? textEl.innerText.trim() : '';
                            
                            const dateEl = card.querySelector('span.rsqaWe, span[class*="date"]');
                            const date_str = dateEl ? dateEl.innerText.trim() : '';
                            
                            // Owner replies deliberately omitted per user preference
                            
                            results.push({
                                review_id,
                                author_name,
                                author_photo,
                                rating,
                                review_text,
                                date_str
                            });
                        } catch(err) {}
                    });
                    return results;
                }''')
                
                # 3. Ingest newly mounted cards into permanent memory dictionary
                prev_total = len(reviews_dict)
                for item in dom_batch:
                    rid = item.get('review_id')
                    if not rid:
                        raw_sig = f"{item.get('author_name')}_{item.get('rating')}_{item.get('review_text')[:50]}_{item.get('date_str')}"
                        rid = "gbr_" + hashlib.md5(raw_sig.encode()).hexdigest()
                        
                    if rid not in reviews_dict:
                        reviews_dict[rid] = {
                            "google_review_id": rid,
                            "author_name": item.get('author_name') or 'Anonymous',
                            "author_photo_url": item.get('author_photo') or '',
                            "rating": int(item.get('rating') or 5),
                            "review_text": item.get('review_text') or '',
                            "review_timestamp": item.get('date_str') or '',
                            "owner_reply": ''
                        }
                
                current_total = len(reviews_dict)
                
                # Check target limit
                if current_total >= max_reviews:
                    print(f"[GBR-Scraper] Reached target limit of {max_reviews} reviews.", flush=True)
                    break
                    
                # Track stagnant attempts
                if current_total > prev_total:
                    stagnant_cycles = 0
                    if (scroll_step + 1) % 5 == 0 or current_total >= 50:
                        print(f"[GBR-Scraper] Harvested {current_total} unique reviews so far (scroll cycle {scroll_step + 1})...", flush=True)
                else:
                    stagnant_cycles += 1
                    if stagnant_cycles >= 6:
                        print(f"[GBR-Scraper] No new reviews appeared after 6 retries. Reached end of listing ({current_total} reviews).", flush=True)
                        break
                
                # 4. Trigger next batch: scroll last visible card into view + scroll container + keyboard scroll
                await page.evaluate(f'''() => {{
                    const cards = document.querySelectorAll('div.jftiEf, div[data-review-id]');
                    if (cards.length > 0) {{
                        cards[cards.length - 1].scrollIntoView({{ behavior: 'smooth', block: 'end' }});
                    }}
                    const container = document.querySelector('{scroll_selector}');
                    if (container) {{
                        container.scrollTop = container.scrollHeight;
                    }} else {{
                        window.scrollBy(0, 1500);
                    }}
                }}''')
                
                try:
                    await page.keyboard.press("PageDown")
                except Exception:
                    pass
                
                # 5. User-specified ~2s gap between batch fetches to allow network load & prevent throttling
                await page.wait_for_timeout(2000)
            
            reviews_list = list(reviews_dict.values())
            print(f"[GBR-Scraper] Harvesting complete! Total unique reviews captured: {len(reviews_list)}", flush=True)
            
        except Exception as e:
            print(f"[GBR-Scraper] Browser extraction error: {e}", flush=True)
        finally:
            await browser.close()
            
    return reviews_list


async def extract_reviews_via_serpapi(
    data_id: str,
    api_key: str,
    max_reviews: int = 1000,
    delay_seconds: float = 2.0
) -> List[Dict[str, Any]]:
    """
    Extracts all reviews using SerpApi Google Maps reviews engine.
    - Paginates through all pages using next_page_token
    - Enforces a 2-second delay between batches to prevent throttling (user requirement)
    - Sets owner_reply to empty string (user requirement: omit owner replies)
    """
    all_reviews = []
    next_page_token = None
    page = 0
    max_pages = max(1, (max_reviews // 10) + 10)
    
    print(f"[GBR-SerpApi] Starting batch extraction for data_id {data_id} (target: {max_reviews}, delay: {delay_seconds}s)...", flush=True)

    async with httpx.AsyncClient(timeout=30.0) as client:
        while len(all_reviews) < max_reviews and page < max_pages:
            page += 1
            params = {
                "engine": "google_maps_reviews",
                "data_id": data_id,
                "api_key": api_key,
                "hl": "en",
                "sort_by": "newestFirst"
            }
            if next_page_token:
                params["next_page_token"] = next_page_token

            try:
                resp = await client.get("https://serpapi.com/search.json", params=params)
            except Exception as e:
                print(f"[GBR-SerpApi] Request failed on page {page}: {e}", flush=True)
                break

            if resp.status_code != 200:
                print(f"[GBR-SerpApi] Page {page} returned status {resp.status_code}: {resp.text[:200]}", flush=True)
                break

            try:
                data = resp.json()
            except Exception as e:
                print(f"[GBR-SerpApi] Failed to parse JSON on page {page}: {e}", flush=True)
                break

            reviews = data.get("reviews", [])
            if not reviews:
                print(f"[GBR-SerpApi] Page {page}: No more reviews returned.", flush=True)
                break

            for r in reviews:
                rev_id = r.get("review_id") or ""
                user_info = r.get("user") or {}
                author_name = user_info.get("name") or "Anonymous"
                author_photo = user_info.get("thumbnail") or ""
                rating = int(r.get("rating", 5))
                snippet = (r.get("extracted_snippet") or {}).get("original") or r.get("snippet") or r.get("review_text") or ""
                date_str = r.get("date") or ""
                iso_date = r.get("iso_date") or ""

                if not rev_id:
                    rev_id = "gbr_" + hashlib.md5(f"{author_name}{snippet}{date_str}".encode()).hexdigest()

                all_reviews.append({
                    "google_review_id": rev_id,
                    "author_name": author_name,
                    "author_photo_url": author_photo,
                    "rating": rating,
                    "review_text": snippet,
                    "review_timestamp": date_str,
                    "review_datetime": iso_date,
                    "owner_reply": "",      # User requirement: omit owner reply
                    "owner_reply_date": ""
                })

                if len(all_reviews) >= max_reviews:
                    break

            pagination = data.get("serpapi_pagination") or {}
            next_page_token = pagination.get("next_page_token")
            print(f"[GBR-SerpApi] Batch {page}: Harvested {len(reviews)} reviews. Total collected: {len(all_reviews)}", flush=True)

            if not next_page_token or len(all_reviews) >= max_reviews:
                break

            # 2-second delay between batches
            await asyncio.sleep(delay_seconds)

    print(f"[GBR-SerpApi] Complete! Total harvested: {len(all_reviews)} reviews across {page} batches.", flush=True)
    return all_reviews


async def extract_reviews(
    maps_url: str,
    max_reviews: int = 1000,
    sort_by: str = "newest",
    serpapi_key: Optional[str] = None,
    data_id: Optional[str] = None
) -> List[Dict[str, Any]]:
    """
    Unified extraction entry point:
    Prefers the SerpApi multi-batch harvester when data_id and an API key are available,
    falling back to Playwright headless browser.
    """
    target_data_id = data_id
    if not target_data_id and maps_url:
        m = re.search(r'(0x[0-9a-fA-F]+:0x[0-9a-fA-F]+)', maps_url)
        if m:
            target_data_id = m.group(1)
        elif 'cid=' in maps_url:
            target_data_id = maps_url.split('cid=')[-1].split('&')[0]

    active_key = serpapi_key or getattr(settings, 'SERPAPI_KEY', None)

    if target_data_id and active_key:
        try:
            serp_reviews = await extract_reviews_via_serpapi(
                data_id=target_data_id,
                api_key=active_key,
                max_reviews=max_reviews,
                delay_seconds=2.0
            )
            if serp_reviews and len(serp_reviews) > 0:
                return serp_reviews
        except Exception as e:
            print(f"[GBR-Scraper] SerpApi batch extraction error: {e}. Falling back to browser scraper...", flush=True)

    # Fallback to headless Playwright browser
    return await extract_reviews_from_gmaps(
        maps_url=maps_url,
        max_reviews=max_reviews,
        sort_by=sort_by
    )
