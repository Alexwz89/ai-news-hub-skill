#!/usr/bin/env bash
# Daily news pool fetcher — cron entry point
# Usage: bash scripts/run_all.sh [HOURS]
# Cron:  0 6 * * * cd /path/to/daily-news-pool && bash scripts/run_all.sh

set -euo pipefail

HOURS="${1:-48}"
DATE=$(date -u +"%Y-%m-%d")
DIR="$(cd "$(dirname "$0")/.." && pwd)"
OUT="$DIR/data/$DATE"

mkdir -p "$OUT"

echo "[$DATE] Fetching RSS..."
python3 "$DIR/scripts/fetch_rss.py" \
  --sources "$DIR/config/rss-sources.json" \
  --hours "$HOURS" \
  --output "$OUT/rss.json"

echo "[$DATE] Fetching HTML..."
python3 "$DIR/scripts/fetch_html.py" \
  --sources "$DIR/config/html-sources.json" \
  --hours "$HOURS" \
  --output "$OUT/html.json"

echo "[$DATE] Merging & deduplicating..."
python3 "$DIR/scripts/merge.py" \
  --dir "$OUT" \
  --output "$OUT/merged.json"

# Summary
MERGED=$(python3 -c "import json; d=json.load(open('$OUT/merged.json')); print(f\"{d['total_after_dedup']} unique / {d['total_before_dedup']} total, {d['duplicates_removed']} dupes, {d['multi_source_articles']} multi-source\")" 2>/dev/null || echo "?")
echo "[$DATE] Done: $MERGED -> $OUT/"
