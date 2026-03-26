浏览已采集的新闻，不重新抓取。

参数格式：`/news-browse [日期]`
- 日期：YYYY-MM-DD，默认今天

示例：
- `/news-browse` → 今天
- `/news-browse 2026-03-25` → 指定日期

执行步骤：
1. 解析参数，确定日期
2. 运行：`python collect.py --browse --date {日期} --md`
3. 将输出直接呈现给用户

如果该日期没有数据，告知用户并建议运行 `/news` 先采集。
