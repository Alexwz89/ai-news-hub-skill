# AI News Hub Skill

免费 AI 新闻聚合 Skill，从 30+ 公开 RSS/HTML 源采集行业动态。

## 特性

- **30+ 信息源**：覆盖 OpenAI、Anthropic、Google、NVIDIA、Meta 等官方博客，以及 TechCrunch、The Verge 等主流科技媒体
- **双通道采集**：RSS 覆盖广度，HTML 补上 Anthropic 等没有 RSS 的关键源
- **智能去重评分**：URL + 标题相似度去重，多源交叉自动识别热点
- **厂商专区分组**：Anthropic / OpenAI / Google / NVIDIA / Media / Chinese Media 等
- **完全免费**：所有信息源都是公开的 RSS 和网页
- **即装即用**：作为 Claude Code / OpenClaw 的 Skill 直接使用

## 安装

```bash
git clone https://github.com/Alexwz89/ai-news-hub-skill.git
cd ai-news-hub-skill
pip install feedparser
```

## 使用方式

### 作为 Skill（推荐）

将此目录加入你的 Claude Code 或 OpenClaw 工作目录，然后直接说：

- "今天 AI 有什么新闻"
- "Anthropic 这周发了什么"
- "搜一下 Claude Code 相关的消息"

### 命令行直接运行

```bash
# 全局速览（默认 48 小时）
python collect.py --hours 48 --md

# 只看某个厂商
python collect.py --hours 168 --source anthropic

# 关键词搜索
python collect.py --hours 48 --search "sora"

# 浏览已有数据（不重新采集）
python collect.py --browse --md
```

### Slash 命令

在 Claude Code 中使用：
- `/news` — 采集今日新闻
- `/news-browse` — 浏览已采集的数据
- `/news-section Anthropic` — 查看指定专区

## 信息源

| 类型 | 代表源 | 数量 |
|------|--------|------|
| 厂商官方 | OpenAI、Google DeepMind、NVIDIA、Meta AI、Anthropic* | 10+ |
| 顶级研究者 | Andrej Karpathy、Simon Willison、Lilian Weng | 8 |
| 英文媒体 | TechCrunch、The Verge、Ars Technica、Wired | 7 |
| 中文媒体 | 量子位、36Kr | 2 |

*Anthropic 没有 RSS，通过 HTML 通道直接解析官方页面采集。

## 自定义源

编辑 `config/rss-sources.json` 添加/删除 RSS 源，`config/html-sources.json` 管理 HTML 源。

每个源可通过 `"enabled": false` 禁用，无需删除配置。

## 依赖

- Python 3.8+
- feedparser（`pip install feedparser`）

## License

MIT
