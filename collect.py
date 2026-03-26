#!/usr/bin/env python3
"""
Daily News Pool — Interactive collector for AI news.

A skill for Claude Code and other agents to collect, merge, and browse
AI news from RSS and HTML sources.

Usage:
    python collect.py                    # Interactive mode
    python collect.py --hours 48         # Direct mode, skip menu
    python collect.py --hours 24 --json  # Agent mode, JSON only
"""

import argparse
import io
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

# Force UTF-8 output on Windows
if sys.platform == "win32":
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")

DIR = Path(__file__).resolve().parent
SCRIPTS = DIR / "scripts"
DATA = DIR / "data"
CONFIG = DIR / "config"
PYTHON = sys.executable

# Time window presets
PRESETS = [
    ("24h", 24, "Last 24 hours — today's news"),
    ("48h", 48, "Last 2 days — default daily scan"),
    ("72h", 72, "Last 3 days — catch up after a break"),
    ("168h", 168, "Last 7 days — weekly overview"),
]


def banner():
    print()
    print("╔══════════════════════════════════════════╗")
    print("║       📡  Daily News Pool  v1.0          ║")
    print("║   AI News Collector for Topic Research    ║")
    print("╚══════════════════════════════════════════╝")
    print()


def pick_hours_interactive() -> int:
    print("Select time window:")
    print()
    for i, (label, hours, desc) in enumerate(PRESETS, 1):
        marker = " ★" if hours == 48 else ""
        print(f"  [{i}] {label:5s}  {desc}{marker}")
    print(f"  [5] Custom")
    print()

    while True:
        choice = input("Your choice [1-5, default=2]: ").strip()
        if choice == "" or choice == "2":
            return 48
        if choice in ("1", "2", "3", "4"):
            return PRESETS[int(choice) - 1][1]
        if choice == "5":
            custom = input("Enter hours (e.g. 36): ").strip()
            try:
                h = int(custom)
                if 1 <= h <= 720:
                    return h
                print("  Please enter 1-720")
            except ValueError:
                print("  Invalid number")
            continue
        print("  Invalid choice, try again")


def run_fetcher(script: str, sources: str, hours: int, output: Path, filter_ids: list = None, enrich: bool = False) -> dict:
    """Run a fetch script and return parsed JSON result."""
    cmd = [
        PYTHON, str(SCRIPTS / script),
        "--sources", str(DIR / sources),
        "--hours", str(hours),
        "--output", str(output),
    ]
    if filter_ids:
        cmd.extend(["--filter", ",".join(filter_ids)])
    if enrich and script == "fetch_html.py":
        cmd.append("--enrich")
    result = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
    if result.returncode != 0:
        return {"status": "error", "error": result.stderr.strip()[:200]}
    try:
        return json.loads(output.read_text(encoding="utf-8"))
    except Exception as e:
        return {"status": "error", "error": str(e)}


def run_merge(data_dir: Path) -> dict:
    """Run merge script and return parsed JSON result."""
    output = data_dir / "merged.json"
    cmd = [
        PYTHON, str(SCRIPTS / "merge.py"),
        "--dir", str(data_dir),
        "--output", str(output),
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
    if result.returncode != 0:
        return {"status": "error", "error": result.stderr.strip()[:200]}
    try:
        return json.loads(output.read_text(encoding="utf-8"))
    except Exception as e:
        return {"status": "error", "error": str(e)}


def print_summary(merged: dict):
    """Print a human-readable summary of collected news."""
    print()
    print("=" * 55)
    print(f"  Collected: {merged['total_after_dedup']} unique articles")
    print(f"  Deduped:   {merged['duplicates_removed']} duplicates removed")
    print(f"  Multi-src: {merged['multi_source_articles']} covered by 2+ sources")
    print("=" * 55)
    print()

    sections = merged.get("sections", {})
    for section, articles in sections.items():
        if not articles:
            continue
        print(f"── {section} ({len(articles)}) ──")
        for a in articles[:5]:
            score = a.get("score", 0)
            flags = []
            if len(a.get("seen_in", [])) > 1:
                flags.append(f"x{len(a['seen_in'])}")
            if a.get("image"):
                flags.append("img")
            tag = f" [{','.join(flags)}]" if flags else ""
            print(f"  {score:3d}  {a['title'][:65]}{tag}")
        if len(articles) > 5:
            print(f"       ... +{len(articles) - 5} more")
        print()


SECTION_EMOJI = {
    "Anthropic": "🟠", "OpenAI": "🟢", "Google": "🔵",
    "NVIDIA": "🟡", "Meta": "🔮", "Microsoft": "📘",
    "Amazon": "📦", "Hugging Face": "🤗", "Cohere": "🧪",
    "Open Source & Tools": "🔧", "Researchers": "🧑‍🔬",
    "Media": "📰", "Chinese Media": "🇨🇳", "Other": "📌",
}
MEDIA_LIMIT = 10

# Section name -> source_ids (mirrors merge.py SOURCE_SECTION, reversed)
SECTION_SOURCES = {
    "Anthropic": ["anthropic-news-html", "anthropic-engineering-html", "claude-blog-html"],
    "OpenAI": ["openai-rss"],
    "Google": ["deepmind-rss", "gemini-rss", "google-ai-rss"],
    "NVIDIA": ["nvidia-ai-rss"],
    "Meta": ["meta-ai-research-rss", "meta-engineering-rss"],
    "Microsoft": ["microsoft-research-rss"],
    "Amazon": ["amazon-science-rss", "aws-ml-rss"],
    "Hugging Face": ["huggingface-rss"],
    "Cohere": ["cohere-rss"],
    "Open Source & Tools": ["n8n-blog-rss"],
    "Researchers": ["karpathy-rss", "sebastian-raschka-rss", "chip-huyen-rss",
                     "lilian-rss", "simonwillison-rss", "bair-rss",
                     "ai-snakeoil-rss", "the-gradient-rss"],
    "Media": ["techcrunch-ai-rss", "theverge-ai-rss", "mit-tech-review-rss",
              "arstechnica-ai-rss", "wired-ai-rss", "venturebeat-ai-rss",
              "llm-stats-ai-news-html"],
    "Chinese Media": ["synced-rss", "qbitai-rss", "huxiu-rss"],
}


def find_source_ids(query: str) -> list:
    """Find matching source_ids from a query string.
    Matches against section names and source_ids from all config files."""
    q = query.lower()

    # Check section names first
    for section, ids in SECTION_SOURCES.items():
        if q in section.lower():
            return ids

    # Check individual source_ids across config files
    matched = []
    for config_file in ["rss-sources.json", "html-sources.json"]:
        path = CONFIG / config_file
        if not path.exists():
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        sources = data.get("sources", data) if isinstance(data, dict) else data
        for s in sources:
            sid = s.get("id", "")
            name = s.get("name", "")
            if q in sid.lower() or q in name.lower():
                matched.append(sid)

    return matched


def print_markdown_output(merged: dict, hours: int, date_str: str):
    """Print structured Markdown for agent consumption."""
    total = merged.get("total_after_dedup", 0)
    dupes = merged.get("duplicates_removed", 0)
    multi = merged.get("multi_source_articles", 0)
    sections = merged.get("sections", {})

    lines = []
    lines.append(f"## AI 行业新闻速览 — {date_str}（{hours}小时）")
    lines.append("")
    lines.append(f"共 **{total}** 篇 | 去重 **{dupes}** 篇 | **{multi}** 篇多源报道")
    lines.append("")
    lines.append("---")

    for section_name, articles in sections.items():
        if not articles:
            continue

        emoji = SECTION_EMOJI.get(section_name, "📌")
        is_media = section_name == "Media"
        show_articles = articles[:MEDIA_LIMIT] if is_media else articles

        lines.append("")
        lines.append(f"### {emoji} {section_name}（{len(articles)} 篇）")
        lines.append("")

        for a in show_articles:
            score = a.get("score", 0)
            title = a.get("title", "")
            link = a.get("link", "")
            date = a.get("date", "")[:10]
            snippet = a.get("snippet", "")[:200]
            image = a.get("image", "")
            seen_in = a.get("seen_in", [])

            tags = []
            if len(seen_in) > 1:
                tags.append("多源")
            if image:
                tags.append("图")
            tag_str = f" [{','.join(tags)}]" if tags else ""

            lines.append(f"**[{score}]{tag_str} {title}**")
            lines.append(f"- 链接：{link}")
            lines.append(f"- 时间：{date} | 来源：{', '.join(seen_in)}")
            if image:
                lines.append(f"- 封面图：{image}")
            if snippet:
                lines.append(f"- 摘要：{snippet}")
            lines.append("")

        if is_media and len(articles) > MEDIA_LIMIT:
            lines.append(f"*... 还有 {len(articles) - MEDIA_LIMIT} 篇*")
            lines.append("")

    print("\n".join(lines))


def filter_by_source(merged: dict, query: str) -> tuple:
    """Filter merged data by source query. Returns (matched_name, filtered_articles).

    Matching priority:
    1. Section name (e.g. "Anthropic", "Google", "Media")
    2. Specific source_id in seen_in (e.g. "openai-rss", "simonwillison-rss")

    For section matches, only returns articles whose PRIMARY section matches,
    not articles that happen to be cross-reported by a source in that section.
    """
    q = query.lower()
    matched = []
    matched_name = query

    # Try matching against sections first (use article's own section tag)
    section_match = None
    for section_name in merged.get("sections", {}).keys():
        if q in section_name.lower():
            section_match = section_name
            break

    if section_match:
        matched_name = section_match
        for a in merged.get("articles", []):
            if a.get("section") == section_match:
                matched.append(a)
    else:
        # Match against specific source_id in seen_in
        for a in merged.get("articles", []):
            for src in a.get("seen_in", []):
                source_id = src.split(":", 1)[-1] if ":" in src else src
                if q in source_id.lower():
                    matched_name = source_id
                    matched.append(a)
                    break

    # Dedupe
    seen_links = set()
    deduped = []
    for a in matched:
        link = a.get("link", "")
        if link not in seen_links:
            seen_links.add(link)
            deduped.append(a)

    deduped.sort(key=lambda x: x.get("date", ""), reverse=True)
    return matched_name, deduped


def print_source_markdown(name: str, articles: list, hours: int, date_str: str):
    """Print markdown for a single source/section filter."""
    lines = []
    lines.append(f"## {name} — {len(articles)} 篇（{date_str}，{hours}小时窗口）")
    lines.append("")

    name_lower = name.lower()

    for a in articles:
        score = a.get("score", 0)
        title = a.get("title", "")
        link = a.get("link", "")
        date = a.get("date", "")[:10]
        snippet = a.get("snippet", "")[:300]
        image = a.get("image", "")
        # Only show sources relevant to the queried section/source
        all_seen = a.get("seen_in", [])
        seen_in = [s for s in all_seen if name_lower in s.lower()] or all_seen[:1]

        tags = []
        if len(seen_in) > 1:
            tags.append("多源")
        if image:
            tags.append("图")
        tag_str = f" [{','.join(tags)}]" if tags else ""

        lines.append(f"**[{score}]{tag_str} {title}**")
        lines.append(f"- 链接：{link}")
        lines.append(f"- 时间：{date} | 来源：{', '.join(seen_in)}")
        if image:
            lines.append(f"- 封面图：{image}")
        if snippet:
            lines.append(f"- 摘要：{snippet}")
        lines.append("")

    if not articles:
        lines.append("*该来源在此时间窗口内没有新文章。*")
        lines.append("")

    print("\n".join(lines))


def search_articles(merged: dict, keyword: str) -> list:
    """Search keyword across all articles' titles, snippets, and source names."""
    kw = keyword.lower()
    # Support multiple keywords separated by space (AND logic)
    keywords = kw.split()
    matched = []
    for a in merged.get("articles", []):
        text = " ".join([
            a.get("title", ""),
            a.get("snippet", ""),
            a.get("source_name", ""),
            " ".join(a.get("seen_in", [])),
        ]).lower()
        if all(k in text for k in keywords):
            matched.append(a)
    matched.sort(key=lambda x: -x.get("score", 0))
    return matched


def print_json_output(merged: dict, hours: int, data_dir: Path):
    """Print structured JSON for agent consumption."""
    output = {
        "status": "ok",
        "hours": hours,
        "data_dir": str(data_dir),
        "merged_file": str(data_dir / "merged.json"),
        "total_articles": merged["total_after_dedup"],
        "duplicates_removed": merged["duplicates_removed"],
        "multi_source": merged["multi_source_articles"],
        "section_summary": merged.get("section_summary", {}),
        "top_articles": [],
    }
    # Include top 20 articles for quick agent scanning
    for a in merged.get("articles", [])[:20]:
        output["top_articles"].append({
            "title": a.get("title", ""),
            "link": a.get("link", ""),
            "score": a.get("score", 0),
            "section": a.get("section", ""),
            "image": a.get("image"),
            "seen_in": a.get("seen_in", []),
        })
    print(json.dumps(output, ensure_ascii=False, indent=2))


def browse_section(merged: dict):
    """Interactive section browser."""
    sections = merged.get("sections", {})
    section_list = list(sections.keys())

    if not section_list:
        print("No sections available.")
        return

    while True:
        print()
        print("Browse by section:")
        for i, name in enumerate(section_list, 1):
            count = len(sections[name])
            print(f"  [{i}] {name} ({count})")
        print(f"  [0] Back")
        print()

        choice = input("Section [0 to exit]: ").strip()
        if choice == "0" or choice == "":
            break
        try:
            idx = int(choice) - 1
            if 0 <= idx < len(section_list):
                name = section_list[idx]
                articles = sections[name]
                print(f"\n── {name} ({len(articles)} articles) ──")
                for i, a in enumerate(articles, 1):
                    score = a.get("score", 0)
                    flags = []
                    if len(a.get("seen_in", [])) > 1:
                        flags.append(f"x{len(a['seen_in'])}")
                    if a.get("image"):
                        flags.append("img")
                    tag = f" [{','.join(flags)}]" if flags else ""
                    print(f"  {i:2d}. [{score:3d}] {a['title'][:60]}{tag}")
                    print(f"       {a.get('link', '')[:80]}")
                    snippet = a.get("snippet", "")
                    if snippet:
                        print(f"       {snippet[:100]}...")
                    print()
        except (ValueError, IndexError):
            print("  Invalid choice")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Daily News Pool — AI news collector for topic research",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--hours", type=int, help="Time window in hours (skip interactive menu)")
    parser.add_argument("--json", action="store_true", help="Output JSON summary (for agent consumption)")
    parser.add_argument("--markdown", "--md", action="store_true", help="Output structured Markdown (recommended for agents)")
    parser.add_argument("--source", help="Filter by source: source_id, name, or section (e.g. 'openai', 'Simon', 'Google')")
    parser.add_argument("--search", "-q", help="Search keyword in titles and snippets across all sources (e.g. 'Sora', 'Claude', 'agent')")
    parser.add_argument("--browse", action="store_true", help="Browse previous results without re-fetching")
    parser.add_argument("--date", help="Date to browse (YYYY-MM-DD, default: today)")
    args = parser.parse_args()

    date_str = args.date or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    data_dir = DATA / date_str
    merged_file = data_dir / "merged.json"

    agent_mode = args.json or args.markdown

    # Browse mode: just show existing results
    if args.browse:
        if not merged_file.exists():
            print(f"No data for {date_str}. Run collect first.")
            return 1
        merged = json.loads(merged_file.read_text(encoding="utf-8"))
        if args.search:
            articles = search_articles(merged, args.search)
            print_source_markdown(f"🔍 \"{args.search}\"", articles, 0, date_str)
            return 0
        if args.source:
            name, articles = filter_by_source(merged, args.source)
            print_source_markdown(name, articles, 0, date_str)
            return 0
        if args.markdown:
            print_markdown_output(merged, 0, date_str)
        elif args.json:
            print_json_output(merged, 0, data_dir)
        else:
            print_summary(merged)
            browse_section(merged)
        return 0

    # Determine hours
    if args.hours:
        hours = args.hours
    elif agent_mode:
        hours = 48  # default for agent mode
    else:
        banner()
        hours = pick_hours_interactive()

    if not agent_mode:
        print(f"\n⏳ Collecting news ({hours}h window)...\n")

    data_dir.mkdir(parents=True, exist_ok=True)

    # Resolve source filter IDs
    filter_ids = find_source_ids(args.source) if args.source else None
    rss_ids = [i for i in (filter_ids or []) if not i.endswith("-html")]
    html_ids = [i for i in (filter_ids or []) if i.endswith("-html")]

    # Determine which channels to run
    run_rss = (not filter_ids) or bool(rss_ids)
    run_html = (not filter_ids) or bool(html_ids)

    # Use separate output files when filtering to not overwrite full data
    suffix = "-filtered" if filter_ids else ""

    # Fetch RSS
    if run_rss:
        if not agent_mode:
            label = f" ({len(rss_ids)} sources)" if rss_ids else ""
            print(f"  📡 Fetching RSS{label}...")
        rss_out = data_dir / f"rss{suffix}.json"
        rss = run_fetcher("fetch_rss.py", "config/rss-sources.json", hours, rss_out, rss_ids or None)
        if not agent_mode:
            ok = rss.get("sources_ok", 0)
            total = rss.get("sources_total", 0)
            print(f"     {ok}/{total} sources ok, {rss.get('total_articles', 0)} articles")

    # Fetch HTML
    if run_html:
        if not agent_mode:
            label = f" ({len(html_ids)} sources)" if html_ids else ""
            print(f"  🌐 Fetching HTML{label}...")
        html_out = data_dir / f"html{suffix}.json"
        html = run_fetcher("fetch_html.py", "config/html-sources.json", hours, html_out, html_ids or None, enrich=bool(filter_ids))
        if not agent_mode:
            ok = html.get("sources_ok", 0)
            total = html.get("sources_total", 0)
            print(f"     {ok}/{total} sources ok, {html.get('total_articles', 0)} articles")

    # Merge
    if not agent_mode:
        print("  🔀 Merging & deduplicating...")

    if filter_ids:
        # For filtered runs, merge only the filtered files
        merge_dir = data_dir / "filtered"
        merge_dir.mkdir(exist_ok=True)
        if run_rss:
            import shutil
            shutil.copy2(data_dir / f"rss{suffix}.json", merge_dir / "rss.json")
        if run_html:
            import shutil
            shutil.copy2(data_dir / f"html{suffix}.json", merge_dir / "html.json")
        merged = run_merge(merge_dir)
    else:
        merged = run_merge(data_dir)

    if "status" in merged and merged["status"] == "error":
        print(f"Error: {merged['error']}")
        return 1

    # Search filter output
    if args.search:
        articles = search_articles(merged, args.search)
        print_source_markdown(f"🔍 \"{args.search}\"", articles, hours, date_str)
        return 0

    # Source filter output
    if args.source:
        name, articles = filter_by_source(merged, args.source)
        if not articles:
            # Fallback: show all merged (for single-source runs)
            articles = merged.get("articles", [])
            name = args.source
        print_source_markdown(name, articles, hours, date_str)
        return 0

    # Output
    if args.markdown:
        print_markdown_output(merged, hours, date_str)
    elif args.json:
        print_json_output(merged, hours, data_dir)
    else:
        print_summary(merged)

        # Offer to browse
        while True:
            action = input("What next? [b]rowse sections / [q]uit: ").strip().lower()
            if action in ("b", "browse"):
                browse_section(merged)
            elif action in ("q", "quit", ""):
                print(f"\n📁 Data saved to: {data_dir}/")
                print(f"   merged.json — full results with sections & scores")
                break
            else:
                print("  Enter 'b' or 'q'")

    return 0


if __name__ == "__main__":
    sys.exit(main())
