查看指定专区的全部文章详情。

参数格式：`/news-section [专区名]`
- 专区名：Anthropic / OpenAI / Google / NVIDIA / Meta / Microsoft / Amazon / "Hugging Face" / Researchers / Media / "Chinese Media"

示例：
- `/news-section Anthropic` → Anthropic 专区
- `/news-section Media` → 媒体专区
- `/news-section` → 不指定则列出所有专区让用户选择

执行步骤：
1. 解析参数，确定专区名
2. 运行：`python collect.py --browse --source {专区名}`
3. 将输出直接呈现给用户

未指定专区时，先运行 `python collect.py --browse --json` 获取概览，列出各专区文章数让用户选择。
