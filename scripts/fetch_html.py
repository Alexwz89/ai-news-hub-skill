#!/usr/bin/env python3
"""
Standalone HTML listing page fetcher.

Reads a sources JSON file, fetches HTML pages, extracts article links with dates.
Pure standard library, no external dependencies.

Usage:
    python3 scripts/fetch_html.py --sources config/html-sources.json --output data/2026-03-26/html.json
    python3 scripts/fetch_html.py --sources config/html-sources.json --hours 168 --verbose
"""

import argparse
import html as html_mod
import json
import logging
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlparse
from urllib.request import Request, urlopen

TIMEOUT = 20
MAX_WORKERS = 5
RETRY_COUNT = 2
RETRY_DELAY = 2.0
MAX_BYTES = 2_000_000
MAX_ARTICLES_PER_SOURCE = 20
USER_AGENT = "DailyNewsPool/1.0"

DATE_PATTERNS = [
    "%b %d, %Y",
    "%B %d, %Y",
    "%Y-%m-%d",
    "%Y/%m/%d",
    "%Y-%m-%dT%H:%M:%S%z",
    "%Y-%m-%dT%H:%M:%SZ",
]
DATE_REGEXES = [
    re.compile(r"\b([A-Z][a-z]{2,8} \d{1,2}, \d{4})\b"),
    re.compile(r"\b(\d{4}-\d{2}-\d{2})\b"),
    re.compile(r"\b(\d{4}/\d{2}/\d{2})\b"),
]
DEFAULT_KNOWN_CATEGORIES = {
    "Announcement", "Announcements", "Company", "Event", "Events",
    "Partnership", "Partnerships", "Policy", "Product", "Publication",
    "Research", "Safety",
}
TAG_RE = re.compile(r"<[^>]+>")
WHITESPACE_RE = re.compile(r"\s+")
ANCHOR_RE = re.compile(r'<a\b[^>]*href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', re.IGNORECASE | re.DOTALL)
JSON_LD_RE = re.compile(r'<script[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', re.IGNORECASE | re.DOTALL)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Text helpers
# ---------------------------------------------------------------------------

class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: List[str] = []

    def handle_data(self, data: str) -> None:
        self.parts.append(data)

    def get_text(self) -> str:
        return " ".join(self.parts)


def normalize_whitespace(text: str) -> str:
    return WHITESPACE_RE.sub(" ", text).strip()


def strip_tags(raw_html: str) -> str:
    parser = _TextExtractor()
    try:
        parser.feed(raw_html)
        parser.close()
        return normalize_whitespace(html_mod.unescape(parser.get_text()))
    except Exception:
        return normalize_whitespace(html_mod.unescape(TAG_RE.sub(" ", raw_html)))


def is_safe_url(url: str) -> bool:
    try:
        parsed = urlparse(url.strip())
        return parsed.scheme in ("http", "https")
    except Exception:
        return False


def resolve_link(link: str, base_url: str) -> str:
    if not link:
        return ""
    if link.startswith(("http://", "https://")):
        return link
    resolved = urljoin(base_url, link)
    return resolved if is_safe_url(resolved) else ""


# ---------------------------------------------------------------------------
# Date parsing
# ---------------------------------------------------------------------------

def parse_date(text: str) -> Optional[datetime]:
    if not text:
        return None
    value = text.strip()
    for fmt in DATE_PATTERNS:
        try:
            dt = datetime.strptime(value, fmt)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt
        except ValueError:
            continue
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        return None


def find_date_in_text(text: str) -> Optional[datetime]:
    for pattern in DATE_REGEXES:
        match = pattern.search(text)
        if match:
            parsed = parse_date(match.group(1))
            if parsed:
                return parsed
    return None


# ---------------------------------------------------------------------------
# Link filtering
# ---------------------------------------------------------------------------

def allowed_domains_for_source(source: Dict[str, Any], page_url: str) -> List[str]:
    domains = list(source.get("allowed_domains") or [])
    if not domains:
        host = urlparse(page_url).hostname or ""
        if host:
            domains = [host, host.removeprefix("www.")]
    return [d.lower() for d in domains if d]


def link_allowed(link: str, source: Dict[str, Any], page_url: str) -> bool:
    if not is_safe_url(link):
        return False
    parsed = urlparse(link)
    host = (parsed.hostname or "").lower()
    domains = allowed_domains_for_source(source, page_url)
    if domains and not any(host == d or host.endswith("." + d) for d in domains):
        return False
    include_paths = source.get("include_paths") or []
    if include_paths and not any(piece in parsed.path for piece in include_paths):
        return False
    return True


# ---------------------------------------------------------------------------
# Extractors
# ---------------------------------------------------------------------------

def try_json_loads(payload: str) -> Optional[Any]:
    try:
        return json.loads(payload)
    except json.JSONDecodeError:
        return None


def iter_json_ld_nodes(node: Any) -> Iterable[Dict[str, Any]]:
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from iter_json_ld_nodes(value)
    elif isinstance(node, list):
        for item in node:
            yield from iter_json_ld_nodes(item)


def extract_json_ld_articles(content: str, page_url: str, cutoff: datetime) -> List[Dict[str, Any]]:
    articles: List[Dict[str, Any]] = []
    seen = set()
    for match in JSON_LD_RE.finditer(content):
        data = try_json_loads(html_mod.unescape(match.group(1).strip()))
        if data is None:
            continue
        for node in iter_json_ld_nodes(data):
            raw_type = node.get("@type")
            types = set(str(t) for t in raw_type) if isinstance(raw_type, list) else {str(raw_type)}
            if not types.intersection({"NewsArticle", "Article", "BlogPosting"}):
                continue
            title = normalize_whitespace(str(node.get("headline") or node.get("name") or ""))
            link = resolve_link(str(node.get("url") or ""), page_url)
            published = parse_date(str(node.get("datePublished") or node.get("dateCreated") or ""))
            if not title or not link or not published or published < cutoff:
                continue
            key = link.lower()
            if key in seen:
                continue
            seen.add(key)
            article = {"title": title[:200], "link": link, "date": published.isoformat()}
            section = normalize_whitespace(str(node.get("articleSection") or ""))
            if section:
                article["category"] = section[:60]
            articles.append(article)
    return articles[:MAX_ARTICLES_PER_SOURCE]


def parse_listing_text(text: str, known_categories: Optional[set] = None) -> Tuple[Optional[datetime], str, Optional[str]]:
    known_categories = known_categories or DEFAULT_KNOWN_CATEGORIES
    date_value = find_date_in_text(text)
    if not date_value:
        return None, text, None
    date_match = None
    for pattern in DATE_REGEXES:
        date_match = pattern.search(text)
        if date_match:
            break
    if not date_match:
        return date_value, text, None
    remainder = normalize_whitespace(text[date_match.end():])
    if not remainder:
        return date_value, text, None
    parts = remainder.split()
    category = None
    for size in (2, 1):
        if len(parts) >= size:
            candidate = normalize_whitespace(" ".join(parts[:size]))
            if candidate in known_categories:
                category = candidate
                remainder = normalize_whitespace(" ".join(parts[size:]))
                break
    title = remainder or text
    return date_value, title, category


def extract_anchor_articles(content: str, source: Dict[str, Any], cutoff: datetime, known_categories: Optional[set] = None) -> List[Dict[str, Any]]:
    page_url = source["url"]
    articles: List[Dict[str, Any]] = []
    seen = set()
    title_min_length = int(source.get("title_min_length", 15))
    for match in ANCHOR_RE.finditer(content):
        href, inner_html = match.groups()
        link = resolve_link(href, page_url)
        if not link or not link_allowed(link, source, page_url):
            continue
        text = strip_tags(inner_html)
        if len(text) < title_min_length:
            continue
        date_value, title, category = parse_listing_text(text, known_categories=known_categories)
        if not date_value:
            snippet = content[max(0, match.start() - 600): min(len(content), match.end() + 600)]
            date_value = find_date_in_text(strip_tags(snippet))
        if not date_value or date_value < cutoff:
            continue
        title = normalize_whitespace(title)
        if len(title) < title_min_length:
            continue
        key = link.lower()
        if key in seen:
            continue
        seen.add(key)
        article = {"title": title[:200], "link": link, "date": date_value.isoformat()}
        if category:
            article["category"] = category[:60]
        articles.append(article)
    articles.sort(key=lambda item: item["date"], reverse=True)
    return articles[:int(source.get("max_articles", MAX_ARTICLES_PER_SOURCE))]


def extract_generic(content: str, source: Dict[str, Any], cutoff: datetime) -> List[Dict[str, Any]]:
    json_ld = extract_json_ld_articles(content, source["url"], cutoff)
    if json_ld:
        return json_ld
    return extract_anchor_articles(content, source, cutoff)


def extract_anthropic_news(content: str, source: Dict[str, Any], cutoff: datetime) -> List[Dict[str, Any]]:
    source = dict(source)
    source.setdefault("allowed_domains", ["www.anthropic.com", "anthropic.com"])
    source.setdefault("include_paths", ["/news/"])
    source.setdefault("title_min_length", 20)
    known = {"Announcements", "Policy", "Product", "Research", "Safety"}
    articles = extract_json_ld_articles(content, source["url"], cutoff)
    if articles:
        return articles
    return extract_anchor_articles(content, source, cutoff, known_categories=known)


def extract_anthropic_embedded_json(content: str, source: Dict[str, Any], cutoff: datetime) -> List[Dict[str, Any]]:
    """Extract articles from Anthropic's embedded JSON data (engineering blog, news).

    These pages embed article data as JSON objects in script tags with fields:
    title, summary, slug, publishedOn, subjects.
    """
    articles = []
    seen = set()
    base_path = source.get("include_paths", ["/engineering/"])[0]
    base_url = source["url"].rstrip("/").rsplit("/", 1)[0]  # https://www.anthropic.com
    max_articles = int(source.get("max_articles", MAX_ARTICLES_PER_SOURCE))

    # Anthropic embeds data as double-escaped JSON (\\" in script tags).
    # Unescape one level so standard JSON patterns work.
    norm = content.replace('\\"', '"')

    # Use simple non-greedy patterns that work reliably
    # Find all summary+title pairs
    for m in re.finditer(r'"summary":"([^"]{10,500})","title":"([^"]{5,200})"', norm):
        summary = m.group(1).replace("\\n", " ").strip()
        title = m.group(2).strip()

        if not title or len(title) < 10:
            continue

        # Slug is BEFORE the summary/title; date can be before or after
        ctx_before = norm[max(0, m.start() - 2000):m.start()]
        ctx_after = norm[m.end():min(len(norm), m.end() + 600)]
        ctx_full = ctx_before + norm[m.start():m.end()] + ctx_after

        # Find the LAST slug before this title (belongs to this article)
        all_slugs = re.findall(r'"current":"([^"]+)"', ctx_before)
        slug_m_val = all_slugs[-1] if all_slugs else None
        date_m = re.search(r'"publishedOn":"([^"]+)"', ctx_full)

        if not slug_m_val or not date_m:
            continue

        slug = slug_m_val
        pub_date = parse_date(date_m.group(1))
        if not pub_date or pub_date < cutoff:
            continue

        link = f"{base_url}{base_path}{slug}"
        if link in seen:
            continue
        seen.add(link)

        article = {
            "title": title[:200],
            "link": link,
            "date": pub_date.isoformat(),
            "snippet": summary[:500],
        }

        # Extract category/subject
        subj_m = re.search(r'"label":"([^"]+)"', ctx_full)
        if subj_m:
            article["category"] = subj_m.group(1)[:60]

        articles.append(article)

    articles.sort(key=lambda x: x["date"], reverse=True)
    return articles[:max_articles]


def enrich_with_snippets(articles: List[Dict[str, Any]], max_enrich: int = 10) -> List[Dict[str, Any]]:
    """For articles missing snippets, fetch the article page and extract a summary.

    Only enriches articles that have no snippet. Fetches each page and extracts
    the first meaningful paragraph(s) as a snippet.
    """
    for a in articles[:max_enrich]:
        if a.get("snippet"):
            continue
        link = a.get("link", "")
        if not link:
            continue
        try:
            page_html = fetch_url(link)

            # Extract meta description (handle both attribute orders)
            desc = ""
            for meta_pattern in [
                r'<meta[^>]*property=["\']og:description["\'][^>]*content=["\']([^"\']{20,500})["\']',
                r'<meta[^>]*content=["\']([^"\']{20,500})["\'][^>]*property=["\']og:description["\']',
                r'<meta[^>]*name=["\']description["\'][^>]*content=["\']([^"\']{20,500})["\']',
                r'<meta[^>]*content=["\']([^"\']{20,500})["\'][^>]*name=["\']description["\']',
            ]:
                meta_m = re.search(meta_pattern, page_html, re.IGNORECASE)
                if meta_m:
                    desc = normalize_whitespace(strip_tags(meta_m.group(1)))
                    break

            if desc:
                a["snippet"] = desc[:500]

            # Also grab og:image if article has no image
            if not a.get("image"):
                for img_pattern in [
                    r'<meta[^>]*property=["\']og:image["\'][^>]*content=["\']([^"\']+)["\']',
                    r'<meta[^>]*content=["\']([^"\']+)["\'][^>]*property=["\']og:image["\']',
                ]:
                    img_m = re.search(img_pattern, page_html, re.IGNORECASE)
                    if img_m:
                        a["image"] = img_m.group(1)
                        break
        except Exception:
            continue
    return articles


# Sources that should have their articles enriched with snippets from article pages
ENRICH_SOURCES = {"claude-blog-html", "anthropic-news-html"}

# Extractor registry: source_id -> (name, function)
SITE_EXTRACTORS: Dict[str, Tuple[str, Callable]] = {
    "anthropic-news-html": ("anthropic-news-v1", extract_anthropic_news),
    "anthropic-engineering-html": ("anthropic-eng-v1", extract_anthropic_embedded_json),
}


# ---------------------------------------------------------------------------
# Fetch with retry
# ---------------------------------------------------------------------------

def fetch_url(url: str) -> str:
    request = Request(url, headers={"User-Agent": USER_AGENT})
    with urlopen(request, timeout=TIMEOUT) as response:
        raw = response.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise ValueError(f"HTML page too large: {len(raw)} bytes")
        charset = response.headers.get_content_charset() or "utf-8"
        return raw.decode(charset, errors="replace")


def fetch_source(source: Dict[str, Any], cutoff: datetime, enrich: bool = False) -> Dict[str, Any]:
    source_id = source["id"]
    url = source["url"]
    extractor_name = "generic-listing-v1"

    for attempt in range(RETRY_COUNT + 1):
        try:
            content = fetch_url(url)
            ext_entry = SITE_EXTRACTORS.get(source_id)
            if ext_entry:
                extractor_name, extractor_fn = ext_entry
            else:
                extractor_fn = extract_generic
            articles = extractor_fn(content, source, cutoff)
            for a in articles:
                a["source_id"] = source_id
                a["source_name"] = source.get("name", source_id)
                a["topics"] = source.get("topics", [])

            # Enrich articles missing snippets by fetching article pages
            if enrich and source_id in ENRICH_SOURCES:
                logger.info("Enriching %d articles from %s...", len(articles), source_id)
                articles = enrich_with_snippets(articles)

            return {
                "source_id": source_id,
                "name": source.get("name", source_id),
                "url": url,
                "extractor": extractor_name,
                "status": "ok",
                "count": len(articles),
                "articles": articles,
            }
        except HTTPError as exc:
            error_msg = f"HTTP {exc.code}"
            logger.warning("Error fetching %s: %s", source_id, error_msg)
        except (URLError, OSError, ValueError) as exc:
            error_msg = str(exc)
            logger.warning("Error fetching %s: %s", source_id, error_msg)
        except Exception as exc:
            error_msg = str(exc)
            logger.error("Unexpected error for %s: %s", source_id, error_msg)

        if attempt < RETRY_COUNT:
            time.sleep(RETRY_DELAY * (attempt + 1))

    return {
        "source_id": source_id,
        "name": source.get("name", source_id),
        "url": url,
        "extractor": extractor_name,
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
    parser = argparse.ArgumentParser(description="Fetch HTML listing pages and extract articles")
    parser.add_argument("--sources", type=Path, required=True, help="Sources JSON file")
    parser.add_argument("--hours", type=int, default=48, help="Time window in hours (default: 48)")
    parser.add_argument("--filter", help="Comma-separated source IDs to include (skip others)")
    parser.add_argument("--enrich", action="store_true", help="Fetch article pages to fill missing snippets")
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
    logger.info("Fetching %d HTML sources (window: %dh)", len(sources), args.hours)

    results = []
    with ThreadPoolExecutor(max_workers=min(MAX_WORKERS, max(1, len(sources)))) as pool:
        futures = {pool.submit(fetch_source, s, cutoff, args.enrich): s for s in sources}
        for future in as_completed(futures):
            results.append(future.result())

    results.sort(key=lambda x: x.get("source_id", ""))
    ok = sum(1 for r in results if r["status"] == "ok")
    total = sum(r["count"] for r in results)

    output = {
        "channel": "html",
        "generated": datetime.now(timezone.utc).isoformat(),
        "hours": args.hours,
        "sources_total": len(results),
        "sources_ok": ok,
        "total_articles": total,
        "sources": results,
    }

    json_str = json.dumps(output, ensure_ascii=False, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json_str, encoding="utf-8")
        logger.info("Done: %d/%d sources ok, %d articles -> %s", ok, len(results), total, args.output)
    else:
        print(json_str)

    return 0


if __name__ == "__main__":
    sys.exit(main())
