#!/usr/bin/env python3
"""
Standalone RSS/Atom feed fetcher.

Reads a sources JSON file, fetches feeds in parallel, outputs structured JSON.
No external dependencies required (feedparser optional for better parsing).

Usage:
    python3 scripts/fetch_rss.py --sources config/rss-sources.json --output data/2026-03-26/rss.json
    python3 scripts/fetch_rss.py --sources config/rss-sources.json --hours 72 --verbose
"""

import argparse
import json
import logging
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional
from html import unescape as html_unescape
from urllib.error import URLError
from urllib.parse import urljoin
from urllib.request import Request, urlopen

try:
    import feedparser
    HAS_FEEDPARSER = True
except ImportError:
    HAS_FEEDPARSER = False

TIMEOUT = 15
MAX_WORKERS = 10
MAX_ARTICLES_PER_FEED = 20
RETRY_COUNT = 1
RETRY_DELAY = 1.0

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Date parsing
# ---------------------------------------------------------------------------

def parse_date(s: str) -> Optional[datetime]:
    if not s:
        return None
    s = s.strip()
    formats = [
        "%a, %d %b %Y %H:%M:%S %z",
        "%a, %d %b %Y %H:%M:%S %Z",
        "%Y-%m-%dT%H:%M:%S%z",
        "%Y-%m-%dT%H:%M:%SZ",
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d",
    ]
    for fmt in formats:
        try:
            dt = datetime.strptime(s, fmt)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt
        except ValueError:
            continue
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return dt
    except (ValueError, AttributeError):
        return None


# ---------------------------------------------------------------------------
# XML helpers
# ---------------------------------------------------------------------------

def extract_cdata(text: str) -> str:
    m = re.search(r"<!\[CDATA\[(.*?)\]\]>", text, re.DOTALL)
    return m.group(1) if m else text


def strip_tags(html: str) -> str:
    return re.sub(r"<[^>]+>", "", html).strip()


def get_tag(xml: str, tag: str) -> str:
    m = re.search(rf"<{tag}[^>]*>(.*?)</{tag}>", xml, re.DOTALL | re.IGNORECASE)
    return extract_cdata(m.group(1)).strip() if m else ""


def resolve_link(link: str, base_url: str) -> str:
    if not link:
        return link
    if link.startswith(("http://", "https://")):
        return link
    resolved = urljoin(base_url, link)
    if not resolved.startswith(("http://", "https://")):
        return ""
    return resolved


# ---------------------------------------------------------------------------
# Image extraction
# ---------------------------------------------------------------------------

IMG_SRC_RE = re.compile(r'<img[^>]*\bsrc=["\']([^"\']+)["\']', re.IGNORECASE)


def extract_images_feedparser(entry) -> List[str]:
    """Extract image URLs from a feedparser entry, ordered by quality."""
    images = []
    seen = set()

    def add(url: str) -> None:
        if url and url.startswith(("http://", "https://")) and url not in seen:
            seen.add(url)
            images.append(url)

    # 1. media:content (best quality, often has width/height)
    if hasattr(entry, "media_content") and entry.media_content:
        for mc in entry.media_content:
            if "image" in mc.get("type", "") or mc.get("medium") == "image":
                add(mc.get("url", ""))

    # 2. media:thumbnail
    if hasattr(entry, "media_thumbnail") and entry.media_thumbnail:
        for mt in entry.media_thumbnail:
            add(mt.get("url", ""))

    # 3. enclosures (standard RSS attachments)
    if hasattr(entry, "enclosures") and entry.enclosures:
        for enc in entry.enclosures:
            if "image" in enc.get("type", ""):
                add(enc.get("href", "") or enc.get("url", ""))

    # 4. <img> tags in summary/content (fallback)
    for field in ["summary", "content"]:
        val = ""
        if field == "content" and hasattr(entry, "content") and entry.content:
            val = entry.content[0].get("value", "")
        elif hasattr(entry, field):
            val = getattr(entry, field, "") or ""
        if val:
            for m in IMG_SRC_RE.finditer(val):
                add(m.group(1))

    return images


def extract_images_regex(block: str) -> List[str]:
    """Extract image URLs from raw XML block."""
    images = []
    seen = set()

    def add(url: str) -> None:
        if url and url.startswith(("http://", "https://")) and url not in seen:
            seen.add(url)
            images.append(url)

    # media:content url
    for m in re.finditer(r'<media:content[^>]*url=["\']([^"\']+)["\']', block, re.IGNORECASE):
        add(m.group(1))
    # media:thumbnail url
    for m in re.finditer(r'<media:thumbnail[^>]*url=["\']([^"\']+)["\']', block, re.IGNORECASE):
        add(m.group(1))
    # enclosure with image type
    for m in re.finditer(r'<enclosure[^>]*url=["\']([^"\']+)["\'][^>]*type=["\']image/[^"\']*["\']', block, re.IGNORECASE):
        add(m.group(1))
    # <img> in description/content
    desc = get_tag(block, "description") or get_tag(block, "content:encoded") or get_tag(block, "summary") or get_tag(block, "content")
    for m in IMG_SRC_RE.finditer(html_unescape(desc)):
        add(m.group(1))

    return images


# ---------------------------------------------------------------------------
# Feed parsing
# ---------------------------------------------------------------------------

def parse_feed_feedparser(content: str, cutoff: datetime, feed_url: str) -> List[Dict[str, Any]]:
    articles = []
    try:
        feed = feedparser.parse(content)
        for entry in feed.entries[:MAX_ARTICLES_PER_FEED]:
            title = entry.get("title", "").strip()
            link = entry.get("link", "").strip()
            pub_date = None
            for date_field in ["published_parsed", "updated_parsed"]:
                if hasattr(entry, date_field) and getattr(entry, date_field):
                    try:
                        pub_date = datetime(*getattr(entry, date_field)[:6], tzinfo=timezone.utc)
                        break
                    except (TypeError, ValueError):
                        continue
            if pub_date is None:
                for date_field in ["published", "updated"]:
                    if hasattr(entry, date_field) and getattr(entry, date_field):
                        pub_date = parse_date(getattr(entry, date_field))
                        if pub_date:
                            break
            snippet = ""
            for desc_field in ["summary", "description", "content"]:
                raw = ""
                if desc_field == "content" and hasattr(entry, "content") and entry.content:
                    raw = entry.content[0].get("value", "")
                elif hasattr(entry, desc_field):
                    raw = getattr(entry, desc_field, "") or ""
                if raw:
                    snippet = strip_tags(html_unescape(raw)).strip()[:500]
                    if len(snippet) > 20:
                        break
            images = extract_images_feedparser(entry)
            if title and link and pub_date and pub_date >= cutoff:
                article = {
                    "title": title[:200],
                    "link": resolve_link(link, feed_url),
                    "date": pub_date.isoformat(),
                    "snippet": snippet,
                }
                if images:
                    article["image"] = images[0]
                    if len(images) > 1:
                        article["images"] = images
                articles.append(article)
    except Exception as e:
        logger.debug("feedparser parsing failed: %s", e)
    return articles


def parse_feed_regex(content: str, cutoff: datetime, feed_url: str) -> List[Dict[str, Any]]:
    articles = []
    # RSS 2.0
    for item in re.finditer(r"<item[^>]*>(.*?)</item>", content, re.DOTALL):
        block = item.group(1)
        title = strip_tags(get_tag(block, "title"))
        link = resolve_link(get_tag(block, "link"), feed_url)
        date_str = get_tag(block, "pubDate") or get_tag(block, "dc:date")
        snippet = strip_tags(html_unescape(get_tag(block, "description") or get_tag(block, "content:encoded")))[:500]
        images = extract_images_regex(block)
        pub = parse_date(date_str)
        if title and link and pub and pub >= cutoff:
            article = {"title": title[:200], "link": link, "date": pub.isoformat(), "snippet": snippet}
            if images:
                article["image"] = images[0]
                if len(images) > 1:
                    article["images"] = images
            articles.append(article)
    # Atom fallback
    if not articles:
        for entry in re.finditer(r"<entry[^>]*>(.*?)</entry>", content, re.DOTALL):
            block = entry.group(1)
            title = strip_tags(get_tag(block, "title"))
            link_m = re.search(r'<link[^>]*href=["\']([^"\']+)["\']', block)
            link = resolve_link(link_m.group(1) if link_m else get_tag(block, "link"), feed_url)
            date_str = get_tag(block, "updated") or get_tag(block, "published")
            snippet = strip_tags(html_unescape(get_tag(block, "summary") or get_tag(block, "content")))[:500]
            images = extract_images_regex(block)
            pub = parse_date(date_str)
            if title and link and pub and pub >= cutoff:
                article = {"title": title[:200], "link": link, "date": pub.isoformat(), "snippet": snippet}
                if images:
                    article["image"] = images[0]
                    if len(images) > 1:
                        article["images"] = images
                articles.append(article)
    return articles[:MAX_ARTICLES_PER_FEED]


def parse_feed(content: str, cutoff: datetime, feed_url: str) -> List[Dict[str, Any]]:
    if HAS_FEEDPARSER:
        articles = parse_feed_feedparser(content, cutoff, feed_url)
        if articles:
            return articles
        logger.debug("feedparser returned no articles, trying regex fallback")
    return parse_feed_regex(content, cutoff, feed_url)


# ---------------------------------------------------------------------------
# Fetch with retry
# ---------------------------------------------------------------------------

def fetch_feed(source: Dict[str, Any], cutoff: datetime) -> Dict[str, Any]:
    source_id = source["id"]
    name = source["name"]
    url = source["url"]
    topics = source.get("topics", [])

    for attempt in range(RETRY_COUNT + 1):
        try:
            req = Request(url, headers={"User-Agent": "DailyNewsPool/1.0"})
            with urlopen(req, timeout=TIMEOUT) as resp:
                final_url = resp.url if hasattr(resp, "url") else url
                content = resp.read().decode("utf-8", errors="replace")

            articles = parse_feed(content, cutoff, final_url)
            for a in articles:
                a["topics"] = topics[:]
                a["source_id"] = source_id
                a["source_name"] = name

            return {
                "source_id": source_id,
                "name": name,
                "url": url,
                "status": "ok",
                "count": len(articles),
                "articles": articles,
            }

        except Exception as e:
            error_msg = str(e)[:200]
            logger.debug("Attempt %d failed for %s: %s", attempt + 1, name, error_msg)
            if attempt < RETRY_COUNT:
                time.sleep(RETRY_DELAY * (2 ** attempt))
                continue
            return {
                "source_id": source_id,
                "name": name,
                "url": url,
                "status": "error",
                "error": error_msg,
                "count": 0,
                "articles": [],
            }


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def load_sources(path: Path) -> List[Dict[str, Any]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    raw = payload.get("sources", payload) if isinstance(payload, dict) else payload
    return [s for s in raw if s.get("enabled", True)]


def main() -> int:
    parser = argparse.ArgumentParser(description="Fetch RSS/Atom feeds and output JSON")
    parser.add_argument("--sources", type=Path, required=True, help="Sources JSON file")
    parser.add_argument("--hours", type=int, default=48, help="Time window in hours (default: 48)")
    parser.add_argument("--filter", help="Comma-separated source IDs to include (skip others)")
    parser.add_argument("--output", "-o", type=Path, help="Output JSON path (default: stdout)")
    parser.add_argument("--verbose", "-v", action="store_true")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        datefmt="%H:%M:%S",
    )

    sources = load_sources(args.sources)
    if args.filter:
        filter_ids = [x.strip().lower() for x in args.filter.split(",")]
        sources = [s for s in sources if s["id"].lower() in filter_ids]
    cutoff = datetime.now(timezone.utc) - timedelta(hours=args.hours)
    logger.info("Fetching %d RSS sources (window: %dh)", len(sources), args.hours)

    results = []
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        futures = {pool.submit(fetch_feed, s, cutoff): s for s in sources}
        for future in as_completed(futures):
            results.append(future.result())

    results.sort(key=lambda x: (-x.get("count", 0)))
    ok = sum(1 for r in results if r["status"] == "ok")
    total = sum(r["count"] for r in results)

    output = {
        "channel": "rss",
        "generated": datetime.now(timezone.utc).isoformat(),
        "hours": args.hours,
        "feedparser_available": HAS_FEEDPARSER,
        "sources_total": len(results),
        "sources_ok": ok,
        "total_articles": total,
        "sources": results,
    }

    json_str = json.dumps(output, ensure_ascii=False, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json_str, encoding="utf-8")
        logger.info("Done: %d/%d feeds ok, %d articles -> %s", ok, len(results), total, args.output)
    else:
        print(json_str)

    return 0


if __name__ == "__main__":
    sys.exit(main())
