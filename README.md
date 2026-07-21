# AI News Feishu

每天聚合 [AI News Radar](https://news.learnprompt.pro/) 与
[agents-radar](https://github.com/duanyytop/agents-radar) 的公开数据，去重后筛选
10 条热门 AI 新闻，并通过飞书群自定义机器人推送中文大纲。

## 功能

- 直接读取 JSON、Markdown，不爬取网页 UI
- 综合上游重要度、多来源数量、HN 热度、GitHub 增长和 Hugging Face 热度排序
- URL 与标题相似度双重去重，优先保留官方原文
- 默认至少包含 5 条 AI News Radar 信号和 3 条 agents-radar 信号
- 生成飞书交互式卡片，保留摘要、来源、热度和原文链接
- GitHub Actions 每天北京时间 09:30 自动运行，也支持手动触发
- 仅使用 Python 标准库，无需安装第三方依赖或配置大模型 API

## 配置飞书

在飞书群内依次进入：`设置 → 群机器人 → 添加机器人 → 自定义机器人`。
建议启用签名校验，然后复制 Webhook 与签名密钥。

在 GitHub 仓库打开：

`Settings → Secrets and variables → Actions → New repository secret`

添加以下两个 Repository secrets：

| Secret | 内容 |
| --- | --- |
| `FEISHU_WEBHOOK` | `https://open.feishu.cn/open-apis/bot/v2/hook/...` |
| `FEISHU_SECRET` | 飞书机器人签名校验密钥 |

不要把 Webhook 或签名密钥提交到仓库。

## 首次测试

进入仓库的 `Actions → Daily AI News → Run workflow` 手动执行。成功后飞书群会
收到一张“AI 每日热门”卡片。

## 本地测试

项目无需安装依赖：

```powershell
python -m unittest discover -s tests -v
python -m src.ai_news_feishu --dry-run --output output/daily-news.json
```

执行真实推送前，在当前终端临时设置环境变量：

```powershell
$env:FEISHU_WEBHOOK = "你的 Webhook"
$env:FEISHU_SECRET = "你的签名密钥"
python -m src.ai_news_feishu
```

关闭终端后临时环境变量即失效。

## 排序说明

1. AI News Radar 使用上游重要度、多来源数量与官方来源标记计算热度。
2. agents-radar 使用 Hacker News 分数/评论、GitHub 当日增长、Hugging Face
   点赞/下载等公开指标计算热度。
3. 相同 URL 或高度相似标题会被合并；若存在官方链接，优先发送官方链接。
4. 通过分类上限避免十条内容全部来自同一领域。

自动摘要来自上游公开数据，重要数字、产品规格和研究结论请以原始链接为准。

