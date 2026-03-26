# CLAUDE.md

This file provides guidance to Claude Code when working with code in this repository.

## Project Overview

AI News Hub Skill — 免费 AI 新闻聚合，从 30+ 公开 RSS/HTML 源采集行业动态，按厂商专区分组，智能去重评分。设计为 Claude Code / OpenClaw 的可共享 Skill。

## Quick Start

```bash
# 安装
pip install feedparser

# 全局速览
python collect.py --hours 48 --md

# 看某个厂商
python collect.py --hours 168 --source anthropic

# 关键词搜索
python collect.py --hours 48 --search "claude"

# 浏览已有数据
python collect.py --browse --md
```

## Architecture

```
collect.py                          # Skill 入口
├── scripts/fetch_rss.py            # RSS 通道（30 源，并行）
├── scripts/fetch_html.py           # HTML 通道（Anthropic 等无 RSS 源）
└── scripts/merge.py                # 去重 + 评分 + 分组
```

## Key Conventions

- Python 3.8+，核心依赖仅 feedparser
- 源配置在 `config/rss-sources.json` 和 `config/html-sources.json`
- `data/` 是 gitignored，采集结果存本地
- 可通过 `"enabled": false` 禁用/启用源
