---
name: ai-news-hub-skill
description: >
  免费 AI 新闻聚合 Skill，从 30+ 公开 RSS/HTML 源采集行业动态。
  按厂商专区分组（Anthropic/OpenAI/Google/NVIDIA/Meta 等），智能去重评分。
  只做客观呈现，不分析不推荐。
  触发词："今天AI有什么新闻"、"最新AI动态"、"采集新闻"、"AI新闻"、
  "看下行业动态"、"新闻速览"、"news"、"有什么新消息"、
  "帮我看下最新的AI消息"、"今天圈里有啥"。
---

# AI 新闻聚合 Skill

安装后，在 Claude Code 或 OpenClaw 中说"今天AI有什么新闻"即可触发。

## 安装

```bash
git clone https://github.com/Alexwz89/ai-news-hub-skill.git
cd ai-news-hub-skill
pip install feedparser
```

将此目录加入你的 Agent 工作目录或 Skill 路径即可。

## 交互流程

触发后**不要直接采集**，先确认用户需求：

1. **意图明确时**（如"OpenAI 这周发了什么"）→ 确认一句就执行
2. **意图模糊时**（如"看下新闻"）→ 先问：
   - 看什么？全局速览 / 某个厂商 / 关键词搜索 / 浏览历史
   - 时间范围？今天(24h) / 近两天(48h) / 近三天(72h) / 本周(168h)

## 命令

```bash
# 全局速览
python collect.py --hours 48 --md

# 只看某个厂商/来源（快，2-3秒）
python collect.py --hours 168 --source anthropic
python collect.py --hours 72 --source openai

# 全网关键词搜索（需全量采集，约30秒）
python collect.py --hours 48 --search "sora"

# 浏览已有数据（不重新采集）
python collect.py --browse --md
python collect.py --browse --source google
python collect.py --browse --search claude
```

`--source` = 只采该厂商官方源（看它自己发了什么）
`--search` = 全网采集后按关键词过滤（看所有人怎么说它）

## 呈现规则（必须遵守）

**collect.py 的输出直接呈现给用户，不要精简成表格。** 每篇文章展示：评分+标题、链接、时间+来源、封面图（如有）、摘要（如有）。

关键规则：

1. **标题保留原文**，不翻译
2. **英文摘要必须翻译成通顺中文**，附上英文原文
3. 中文摘要直接保留，不需要翻译
4. 客观呈现采集结果，结尾给出今天需要关注的行业动向
5. 跨源报道标记 `[多源]`
