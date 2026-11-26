import re
import json
import html as html_lib
import hashlib
from datetime import datetime
from urllib.parse import urlparse
from typing import Dict, Any, List, Optional
import httpx

DEFAULT_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept-Language": "en-US,en;q=0.9",
}


def detect_platform(url: str, hint: Optional[str] = None) -> str:
    if hint and hint.strip() and hint.strip().lower() not in ("auto", "custom"):
        return hint.strip().lower()
    host = (urlparse(url).hostname or "").lower()
    if "surecritic" in host:
        return "surecritic"
    if "trustpilot" in host:
        return "trustpilot"
    if "bbb.org" in host:
        return "bbb"
    if "carfax" in host:
        return "carfax"
    if "dealerrater" in host:
        return "dealerrater"
    if "birdeye" in host:
        return "birdeye"
    if "yelp." in host:
        return "yelp"
    if "tripadvisor" in host:
        return "tripadvisor"
    return "external"


def _strip_tags(raw: str) -> str:
    if not raw:
        return ""
    txt = re.sub(r"<[^>]+>", " ", raw)
    txt = html_lib.unescape(txt)
    return re.sub(r"\s+", " ", txt).strip()


def _parse_date_iso(raw_date: str) -> Optional[str]:
    if not raw_date:
        return None
    s = raw_date.strip()
    for fmt in ("%m/%d/%Y", "%Y-%m-%d", "%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%SZ", "%B %d, %Y", "%b %d, %Y"):
        try:
            dt = datetime.strptime(s[:25], fmt)
            return dt.strftime("%Y-%m-%d %H:%M:%S")
        except Exception:
            continue
    m = re.search(r"(\d{4}-\d{2}-\d{2})", s)
    if m:
        return m.group(1) + " 00:00:00"
    m2 = re.search(r"(\d{1,2})/(\d{1,2})/(\d{4})", s)
    if m2:
        return f"{m2.group(3)}-{int(m2.group(1)):02d}-{int(m2.group(2)):02d} 00:00:00"
    return None


def _extract_jsonld_blocks(page_html: str) -> List[Any]:
    blocks = []
    for raw in re.findall(r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', page_html, re.I | re.S):
        raw = raw.strip()
        if not raw:
            continue
        try:
            data = json.loads(raw)
            if isinstance(data, list):
                blocks.extend(data)
            elif isinstance(data, dict):
                if "@graph" in data and isinstance(data["@graph"], list):
                    blocks.extend(data["@graph"])
                blocks.append(data)
        except Exception:
            continue
    return blocks


async def scrape_surecritic(target_url: str, max_reviews: int = 200) -> Dict[str, Any]:
    parsed = urlparse(target_url)
    base_origin = f"{parsed.scheme}://{parsed.netloc}"
    m_slug = re.search(r"/reviews/([^/?#]+)", parsed.path)
    if not m_slug:
        raise ValueError("Invalid SureCritic URL. Expected format: https://www.surecritic.com/reviews/<business-slug>")
    slug = m_slug.group(1).strip()

    place_meta: Dict[str, Any] = {
        "business_name": "",
        "rating": 0.0,
        "total_reviews": 0,
        "photo_url": "",
        "platform": "surecritic",
    }

    reviews: List[Dict[str, Any]] = []
    seen_ids = set()

    async with httpx.AsyncClient(timeout=20.0, headers=DEFAULT_HEADERS, follow_redirects=True) as client:
        # 1. Fetch profile page for JSON-LD aggregateRating & business metadata
        main_resp = await client.get(f"{base_origin}/reviews/{slug}")
        if main_resp.status_code == 200:
            for blk in _extract_jsonld_blocks(main_resp.text):
                if not isinstance(blk, dict):
                    continue
                if "aggregateRating" in blk and isinstance(blk["aggregateRating"], dict):
                    agg = blk["aggregateRating"]
                    try:
                        place_meta["rating"] = float(agg.get("ratingValue") or 0)
                    except Exception:
                        pass
                    try:
                        place_meta["total_reviews"] = int(agg.get("reviewCount") or agg.get("ratingCount") or 0)
                    except Exception:
                        pass
                    if blk.get("name"):
                        place_meta["business_name"] = str(blk["name"]).strip()
                    img = blk.get("image")
                    if isinstance(img, str):
                        place_meta["photo_url"] = img
                    elif isinstance(img, dict) and img.get("url"):
                        place_meta["photo_url"] = img["url"]

        # 2. Paginate through /reviews/{slug}.js?sort=date_desc&page=N
        max_pages = max(1, min(30, (max_reviews // 10) + 2))
        for page in range(1, max_pages + 1):
            if len(reviews) >= max_reviews:
                break
            js_url = f"{base_origin}/reviews/{slug}.js?sort=date_desc&page={page}"
            resp = await client.get(
                js_url,
                headers={**DEFAULT_HEADERS, "X-Requested-With": "XMLHttpRequest", "Accept": "text/javascript, */*"},
            )
            if resp.status_code != 200:
                break

            m_html = re.search(r"\$\('\.reviews-container'\)\.html\((\".*?\")\);", resp.text, re.S)
            if not m_html:
                break

            raw_js = m_html.group(1)[1:-1]
            chunk_html = (
                raw_js.replace('\\"', '"')
                .replace("\\'", "'")
                .replace("\\/", "/")
                .replace("\\n", "\n")
                .replace("\\t", "\t")
            )

            parts = re.split(r'<div\s+class="review-row"\s+data-review-id="([^"]+)"[^>]*>', chunk_html)
            if len(parts) < 3:
                break

            page_added = 0
            for i in range(1, len(parts), 2):
                rev_id_raw = parts[i].strip()
                block = parts[i + 1] if (i + 1) < len(parts) else ""
                rev_uid = f"surecritic_{rev_id_raw}"
                if rev_uid in seen_ids:
                    continue
                seen_ids.add(rev_uid)

                m_author = re.search(r'<div\s+class="reviewer"[^>]*>(.*?)</div>', block, re.S | re.I)
                author_name = _strip_tags(m_author.group(1)) if m_author else "Verified Customer"

                m_rating = re.search(r'Overall Rating\s+([0-9.]+)/5', block, re.I)
                rating = int(round(float(m_rating.group(1)))) if m_rating else 5
                rating = max(1, min(5, rating))

                m_date = re.search(r'<div\s+class="review-date"[^>]*>(.*?)</div>', block, re.S | re.I)
                date_text = _strip_tags(m_date.group(1)) if m_date else ""
                iso_date = _parse_date_iso(date_text)

                m_title = re.search(r'<div\s+class="review-title"[^>]*>(.*?)</div>', block, re.S | re.I)
                title_text = _strip_tags(m_title.group(1)) if m_title else ""

                m_body = re.search(r'<div\s+class="review-comments"[^>]*>(.*?)</div>', block, re.S | re.I)
                body_text = _strip_tags(m_body.group(1)) if m_body else ""
                full_text = body_text or title_text

                m_reply = re.search(r'<div\s+class="review-note-body"[^>]*>(.*?)</div>', block, re.S | re.I)
                owner_reply = _strip_tags(m_reply.group(1)) if m_reply else ""

                reviews.append({
                    "google_review_id": rev_uid,
                    "author_name": author_name or "Verified Customer",
                    "author_photo_url": "",
                    "rating": rating,
                    "review_text": full_text,
                    "review_timestamp": date_text or "Verified",
                    "review_datetime": iso_date or "",
                    "owner_reply": owner_reply,
                })
                page_added += 1
                if len(reviews) >= max_reviews:
                    break

            if page_added == 0:
                break

    return {"place_meta": place_meta, "reviews": reviews}


async def scrape_universal_jsonld(target_url: str, platform: str, max_reviews: int = 200) -> Dict[str, Any]:
    place_meta: Dict[str, Any] = {
        "business_name": "",
        "rating": 0.0,
        "total_reviews": 0,
        "photo_url": "",
        "platform": platform,
    }
    reviews: List[Dict[str, Any]] = []
    seen_ids = set()

    async with httpx.AsyncClient(timeout=20.0, headers=DEFAULT_HEADERS, follow_redirects=True) as client:
        resp = await client.get(target_url)
        if resp.status_code != 200:
            raise ValueError(f"Target review page returned HTTP {resp.status_code}.")
        page_html = resp.text

        # Check for obvious anti-bot / CAPTCHA gate
        lower_html = page_html.lower()
        if any(k in lower_html for k in ("cf-turnstile", "g-recaptcha", "verify you are human", "captcha-delivery")):
            if "application/ld+json" not in lower_html:
                raise ValueError("Target review website is protected by a CAPTCHA/anti-bot gate and cannot be scraped automatically.")

        # 1. Extract from Schema.org JSON-LD blocks
        for blk in _extract_jsonld_blocks(page_html):
            if not isinstance(blk, dict):
                continue

            if "aggregateRating" in blk and isinstance(blk["aggregateRating"], dict):
                agg = blk["aggregateRating"]
                try:
                    place_meta["rating"] = float(agg.get("ratingValue") or place_meta["rating"] or 0)
                except Exception:
                    pass
                try:
                    place_meta["total_reviews"] = int(agg.get("reviewCount") or agg.get("ratingCount") or place_meta["total_reviews"] or 0)
                except Exception:
                    pass
                if blk.get("name") and not place_meta["business_name"]:
                    place_meta["business_name"] = str(blk["name"]).strip()

            rev_list = []
            if blk.get("@type") == "Review":
                rev_list = [blk]
            elif "review" in blk:
                rv = blk["review"]
                rev_list = rv if isinstance(rv, list) else ([rv] if isinstance(rv, dict) else [])

            for rv in rev_list:
                if not isinstance(rv, dict):
                    continue
                author_raw = rv.get("author", "Customer")
                if isinstance(author_raw, dict):
                    author_name = str(author_raw.get("name") or "Customer").strip()
                else:
                    author_name = str(author_raw or "Customer").strip()

                r_raw = rv.get("reviewRating", {})
                if isinstance(r_raw, dict):
                    r_val = r_raw.get("ratingValue", 5)
                else:
                    r_val = r_raw or 5
                try:
                    rating = max(1, min(5, int(round(float(r_val)))))
                except Exception:
                    rating = 5

                body = _strip_tags(str(rv.get("reviewBody") or rv.get("description") or rv.get("name") or ""))
                date_pub = str(rv.get("datePublished") or "")
                iso_date = _parse_date_iso(date_pub)

                uid_src = f"{platform}|{author_name}|{date_pub}|{body[:80]}"
                rev_uid = f"{platform}_{hashlib.md5(uid_src.encode('utf-8')).hexdigest()[:16]}"
                if rev_uid in seen_ids:
                    continue
                seen_ids.add(rev_uid)

                reviews.append({
                    "google_review_id": rev_uid,
                    "author_name": author_name or "Customer",
                    "author_photo_url": "",
                    "rating": rating,
                    "review_text": body,
                    "review_timestamp": date_pub[:10] if date_pub else "Verified",
                    "review_datetime": iso_date or "",
                    "owner_reply": "",
                })
                if len(reviews) >= max_reviews:
                    break

    return {"place_meta": place_meta, "reviews": reviews}


async def extract_external_reviews(target_url: str, platform: Optional[str] = None, max_reviews: int = 200) -> Dict[str, Any]:
    detected = detect_platform(target_url, platform)
    if detected == "surecritic":
        return await scrape_surecritic(target_url, max_reviews=max_reviews)
    return await scrape_universal_jsonld(target_url, platform=detected, max_reviews=max_reviews)
