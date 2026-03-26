#!/usr/bin/env python3
"""
Merge and deduplicate articles from all channels.

Reads all channel JSON files in a date directory, deduplicates by URL and
title similarity, and outputs a single merged.json.

Usage:
    python3 scripts/merge.py --dir data/2026-03-26
    python3 scripts/merge.py --dir data/2026-03-26 --threshold 0.80 --verbose
"""

import argparse
import json
import logging
import re
import sys
from datetime import datetime, timezone
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

TITLE_SIMILARITY_THRESHOLD = 0.85

# Priority tiers: sources that matter most for AI topic research
# Tier 1: Official vendor blogs — first-hand announcements
# Tier 2: Top AI media / high-signal researchers
# Tier 3: General tech media / supplemental sources
SOURCE_PRIORITY = {
    # Tier 1 — official vendor, first-hand (score 30)
    "openai-rss": 30, "deepmind-rss": 30, "gemini-rss": 30,
    "nvidia-ai-rss": 30, "meta-ai-research-rss": 30, "google-ai-rss": 30,
    "microsoft-research-rss": 30, "anthropic-news-html": 30,
    "anthropic-engineering-html": 30, "claude-blog-html": 30,
    "apple-ml-rss": 30, "huggingface-rss": 28, "cohere-rss": 25,
    # Tier 2 — high-signal researchers & AI-focused media (score 20)
    "karpathy-rss": 22, "sebastian-raschka-rss": 22, "chip-huyen-rss": 22,
    "lilian-rss": 20, "simonwillison-rss": 20,
    "techcrunch-ai-rss": 20, "theverge-ai-rss": 18,
    "mit-tech-review-rss": 18, "synced-rss": 18,
    "n8n-blog-rss": 18, "bair-rss": 18,
    # Tier 3 — general media & supplemental (score 10)
    "arstechnica-ai-rss": 12, "wired-ai-rss": 12, "venturebeat-ai-rss": 12,
    "amazon-science-rss": 12, "aws-ml-rss": 10, "meta-engineering-rss": 10,
    "ai-snakeoil-rss": 10, "the-gradient-rss": 10,
    "qbitai-rss": 10, "huxiu-rss": 8, "llm-stats-ai-news-html": 8,
}

# Source -> vendor/section mapping
SOURCE_SECTION = {
    # Vendors
    "anthropic-news-html": "Anthropic",
    "anthropic-engineering-html": "Anthropic",
    "claude-blog-html": "Anthropic",
    "openai-rss": "OpenAI",
    "deepmind-rss": "Google",
    "gemini-rss": "Google",
    "google-ai-rss": "Google",
    "nvidia-ai-rss": "NVIDIA",
    "meta-ai-research-rss": "Meta",
    "meta-engineering-rss": "Meta",
    "microsoft-research-rss": "Microsoft",
    "amazon-science-rss": "Amazon",
    "aws-ml-rss": "Amazon",
    "apple-ml-rss": "Apple",
    "huggingface-rss": "Hugging Face",
    "cohere-rss": "Cohere",
    # Open Source & Tools
    "n8n-blog-rss": "Open Source & Tools",
    # Researchers
    "karpathy-rss": "Researchers",
    "sebastian-raschka-rss": "Researchers",
    "chip-huyen-rss": "Researchers",
    "lilian-rss": "Researchers",
    "simonwillison-rss": "Researchers",
    "bair-rss": "Researchers",
    "ai-snakeoil-rss": "Researchers",
    "the-gradient-rss": "Researchers",
    # Media
    "techcrunch-ai-rss": "Media",
    "theverge-ai-rss": "Media",
    "mit-tech-review-rss": "Media",
    "arstechnica-ai-rss": "Media",
    "wired-ai-rss": "Media",
    "venturebeat-ai-rss": "Media",
    "llm-stats-ai-news-html": "Media",
    # Chinese Media
    "synced-rss": "Chinese Media",
    "qbitai-rss": "Chinese Media",
    "huxiu-rss": "Chinese Media",
}

# Section display order
SECTION_ORDER = [
    "Anthropic", "OpenAI", "Google", "Meta", "NVIDIA",
    "Microsoft", "Amazon", "Apple",
    "Hugging Face", "Cohere",
    "Open Source & Tools",
    "Researchers",
    "Media",
    "Chinese Media",
    "Other",
]

# CJK Unicode ranges for Chinese detection
CJK_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf]")

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# URL normalization
# ---------------------------------------------------------------------------

def normalize_url(url: str) -> str:
    """Normalize URL for dedup comparison: strip tracking params, trailing slash, scheme."""
    if not url:
        return ""
    try:
        parsed = urlparse(url.lower().strip())
        host = (parsed.hostname or "").removeprefix("www.")
        path = parsed.path.rstrip("/")
        # Strip common tracking params
        return f"{host}{path}"
    except Exception:
        return url.lower().strip()


# ---------------------------------------------------------------------------
# Title normalization
# ---------------------------------------------------------------------------

NOISE_RE = re.compile(r"[\s\-–—|:：，,。.!！?？·•\[\]【】()（）「」''\"]+")


def normalize_title(title: str) -> str:
    """Normalize title for comparison: lowercase, strip punctuation/whitespace."""
    return NOISE_RE.sub("", title.lower()).strip()


def titles_similar(a: str, b: str, threshold: float = TITLE_SIMILARITY_THRESHOLD) -> bool:
    """Check if two titles are similar enough to be the same article."""
    na, nb = normalize_title(a), normalize_title(b)
    if not na or not nb:
        return False
    # Exact match after normalization
    if na == nb:
        return True
    # One contains the other (common for translated/shortened titles)
    if len(na) > 10 and len(nb) > 10:
        if na in nb or nb in na:
            return True
    # Fuzzy match
    return SequenceMatcher(None, na, nb).ratio() >= threshold


# ---------------------------------------------------------------------------
# Merge logic
# ---------------------------------------------------------------------------

def get_section(article: Dict[str, Any]) -> str:
    """Determine which section an article belongs to based on its sources."""
    seen = article.get("seen_in", [])
    sections = set()
    for src in seen:
        source_id = src.split(":", 1)[-1] if ":" in src else src
        section = SOURCE_SECTION.get(source_id)
        if section:
            sections.add(section)

    if not sections:
        # Fallback: check if Chinese by title
        if is_chinese(article.get("title", "")):
            return "Chinese Media"
        return "Other"

    # If multi-section, pick the one with highest priority (lowest index)
    best = min(sections, key=lambda s: SECTION_ORDER.index(s) if s in SECTION_ORDER else 99)
    return best


def group_by_section(articles: List[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
    """Group articles by vendor/section, maintaining score order within each."""
    groups: Dict[str, List[Dict[str, Any]]] = {}
    for a in articles:
        section = get_section(a)
        a["section"] = section
        groups.setdefault(section, []).append(a)

    # Sort within each group by score desc
    for section in groups:
        groups[section].sort(key=lambda x: -x.get("score", 0))

    # Return in display order
    ordered: Dict[str, List[Dict[str, Any]]] = {}
    for section in SECTION_ORDER:
        if section in groups:
            ordered[section] = groups.pop(section)
    # Append any remaining unknown sections
    for section, arts in groups.items():
        ordered[section] = arts

    return ordered


def is_chinese(text: str) -> bool:
    """Detect if text is primarily Chinese by CJK character ratio."""
    if not text:
        return False
    cjk_count = len(CJK_RE.findall(text))
    return cjk_count >= 2 and cjk_count / max(len(text), 1) > 0.15


# Keywords that signal high-importance news in media articles
# (keyword_pattern, bonus_score)
BUZZ_KEYWORDS = [
    # Tier 1 — major product launches, models (high bonus)
    (re.compile(r"\b(GPT[-\s]?5|GPT[-\s]?4\.?5|o[1-4]|Sora|DALL[-\s]?E)\b", re.I), 20),
    (re.compile(r"\b(Claude\s*(Code|4|5|Opus|Sonnet|Haiku))\b", re.I), 20),
    (re.compile(r"\b(Gemini\s*(2|3|Ultra|Pro|Flash))\b", re.I), 20),
    (re.compile(r"\b(Llama\s*[3-5]|Grok[-\s]?[2-4])\b", re.I), 20),
    (re.compile(r"\b(AGI|ASI|superintelligen)", re.I), 15),
    # Tier 2 — vendor names in media (medium bonus)
    (re.compile(r"\bOpenAI\b", re.I), 12),
    (re.compile(r"\bAnthropic\b", re.I), 12),
    (re.compile(r"\bGoogle\s*(AI|DeepMind)\b", re.I), 10),
    (re.compile(r"\bMeta\s*AI\b", re.I), 10),
    (re.compile(r"\bNVIDIA\b", re.I), 10),
    (re.compile(r"\bMicrosoft\b.*\b(AI|Copilot)\b", re.I), 10),
    (re.compile(r"\bApple\b.*\b(AI|Intelligence)\b", re.I), 10),
    # Tier 3 — general AI buzz (small bonus)
    (re.compile(r"\b(open[-\s]?source|AI\s*agent|autonomous)\b", re.I), 5),
    (re.compile(r"\b(billion|massive|breakthrough|disrupt)\b", re.I), 3),
    # Chinese keywords
    (re.compile(r"(大模型|开源|发布|震撼|炸裂|颠覆|突破|融资)", re.I), 8),
    (re.compile(r"(OpenAI|Anthropic|英伟达|谷歌|微软|苹果|Meta)", re.I), 10),
]


def compute_buzz_score(title: str, snippet: str) -> int:
    """Score based on keyword mentions in title and snippet."""
    text = f"{title} {snippet}"
    score = 0
    matched = set()
    for pattern, bonus in BUZZ_KEYWORDS:
        if pattern.search(text) and id(pattern) not in matched:
            matched.add(id(pattern))
            score += bonus
    return score


def compute_score(article: Dict[str, Any]) -> int:
    """Score article by source importance, multi-source signal, and content richness."""
    score = 0

    # Source priority (best source wins)
    seen = article.get("seen_in", [])
    for src in seen:
        # src format: "channel:source_id"
        source_id = src.split(":", 1)[-1] if ":" in src else src
        score = max(score, SOURCE_PRIORITY.get(source_id, 5))

    # Multi-source bonus: covered by N sources = important
    if len(seen) > 1:
        score += 10 * (len(seen) - 1)

    # Buzz keyword bonus (especially impactful for media articles)
    score += compute_buzz_score(
        article.get("title", ""),
        article.get("snippet", ""),
    )

    # Has image bonus
    if article.get("image"):
        score += 3

    # Has substantial snippet
    if len(article.get("snippet", "")) > 100:
        score += 2

    return score


def pick_best(existing: Dict[str, Any], new: Dict[str, Any]) -> Dict[str, Any]:
    """Merge two duplicate articles, keeping the richer one."""
    # Keep the one with more content
    e_score = len(existing.get("snippet", "")) + (100 if existing.get("image") else 0)
    n_score = len(new.get("snippet", "")) + (100 if new.get("image") else 0)

    best = existing if e_score >= n_score else new
    other = new if e_score >= n_score else existing

    # Merge sources list
    sources = list(best.get("seen_in", []))
    for s in other.get("seen_in", []):
        if s not in sources:
            sources.append(s)
    best["seen_in"] = sources

    # Take image from other if best doesn't have one
    if not best.get("image") and other.get("image"):
        best["image"] = other["image"]
        if other.get("images"):
            best["images"] = other["images"]

    # Take longer snippet
    if len(other.get("snippet", "")) > len(best.get("snippet", "")):
        best["snippet"] = other["snippet"]

    return best


def merge_articles(all_articles: List[Dict[str, Any]], threshold: float) -> List[Dict[str, Any]]:
    """Deduplicate articles by URL and title similarity."""
    url_index: Dict[str, int] = {}       # normalized_url -> index in merged
    title_index: List[Tuple[str, int]] = []  # (normalized_title, index) for fuzzy matching
    merged: List[Dict[str, Any]] = []

    duplicates = 0

    for article in all_articles:
        norm_url = normalize_url(article.get("link", ""))
        norm_title = normalize_title(article.get("title", ""))

        # 1. Check URL match
        if norm_url and norm_url in url_index:
            idx = url_index[norm_url]
            merged[idx] = pick_best(merged[idx], article)
            duplicates += 1
            continue

        # 2. Check title similarity
        found = False
        for existing_title, idx in title_index:
            if titles_similar(article.get("title", ""), merged[idx].get("title", ""), threshold):
                merged[idx] = pick_best(merged[idx], article)
                # Also register this URL
                if norm_url:
                    url_index[norm_url] = idx
                duplicates += 1
                found = True
                break

        if found:
            continue

        # 3. New unique article
        idx = len(merged)
        merged.append(article)
        if norm_url:
            url_index[norm_url] = idx
        if norm_title:
            title_index.append((norm_title, idx))

    logger.info("Dedup: %d duplicates removed from %d articles -> %d unique",
                duplicates, len(all_articles), len(merged))
    return merged


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def load_channel_articles(filepath: Path) -> List[Dict[str, Any]]:
    """Load articles from a channel JSON file, tagging each with source channel."""
    data = json.loads(filepath.read_text(encoding="utf-8"))
    channel = data.get("channel", filepath.stem)
    articles = []
    for source in data.get("sources", []):
        if source.get("status") != "ok":
            continue
        for article in source.get("articles", []):
            article["seen_in"] = [f"{channel}:{source.get('source_id', source.get('name', '?'))}"]
            articles.append(article)
    return articles


def main() -> int:
    parser = argparse.ArgumentParser(description="Merge and deduplicate articles from all channels")
    parser.add_argument("--dir", type=Path, required=True, help="Date directory containing channel JSON files")
    parser.add_argument("--threshold", type=float, default=TITLE_SIMILARITY_THRESHOLD,
                        help=f"Title similarity threshold (default: {TITLE_SIMILARITY_THRESHOLD})")
    parser.add_argument("--output", "-o", type=Path, help="Output path (default: {dir}/merged.json)")
    parser.add_argument("--verbose", "-v", action="store_true")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        datefmt="%H:%M:%S",
    )

    # Find all channel JSON files (exclude merged.json itself)
    channel_files = [f for f in sorted(args.dir.glob("*.json")) if f.stem != "merged"]
    if not channel_files:
        logger.error("No channel JSON files found in %s", args.dir)
        return 1

    # Load all articles
    all_articles: List[Dict[str, Any]] = []
    for f in channel_files:
        articles = load_channel_articles(f)
        logger.info("Loaded %d articles from %s", len(articles), f.name)
        all_articles.append(articles)

    flat = [a for batch in all_articles for a in batch]

    # Sort by date descending before merge (so newer articles are preferred)
    flat.sort(key=lambda x: x.get("date", ""), reverse=True)

    # Merge and dedup
    merged = merge_articles(flat, args.threshold)

    # Score and tag each article
    for a in merged:
        a["score"] = compute_score(a)
        a["lang"] = "zh" if is_chinese(a.get("title", "")) else "en"

    # Group by vendor/section
    sections = group_by_section(merged)

    # Also build flat list sorted by score for quick scanning
    all_sorted = sorted(merged, key=lambda x: -x.get("score", 0))

    # Count multi-source articles
    multi = sum(1 for a in merged if len(a.get("seen_in", [])) > 1)

    # Section summary
    section_summary = {name: len(arts) for name, arts in sections.items()}

    output = {
        "generated": datetime.now(timezone.utc).isoformat(),
        "channels": [f.stem for f in channel_files],
        "total_before_dedup": len(flat),
        "total_after_dedup": len(all_sorted),
        "duplicates_removed": len(flat) - len(all_sorted),
        "multi_source_articles": multi,
        "section_summary": section_summary,
        "sections": sections,
        "articles": all_sorted,
    }

    out_path = args.output or (args.dir / "merged.json")
    out_path.write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")
    logger.info("Merged: %d -> %d articles (%d dupes, %d multi-source) -> %s",
                len(flat), len(merged), len(flat) - len(merged), multi, out_path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
