import unittest

from src.ai_news_feishu import (
    Candidate,
    category_for,
    deduplicate,
    display_title,
    feishu_sign,
    parse_agents_table,
    select_top,
    title_similarity,
)


class NewsPipelineTests(unittest.TestCase):
    def test_display_title_prefers_chinese_side(self) -> None:
        self.assertEqual(display_title("发布新模型 / Introducing a new model"), "发布新模型")

    def test_similar_bilingual_titles_match(self) -> None:
        score = title_similarity("OpenAI 发布长周期模型安全研究", "OpenAI长周期模型安全对齐研究发布")
        self.assertGreaterEqual(score, 0.66)

    def test_deduplicate_merges_origins_and_prefers_official(self) -> None:
        hn = Candidate(
            title="OpenAI 发布长周期模型安全研究",
            url="https://news.ycombinator.com/item?id=1",
            summary="社区讨论",
            category="论文与研究",
            score=88,
            origins={"agents-radar"},
        )
        official = Candidate(
            title="OpenAI长周期模型安全对齐研究发布",
            url="https://openai.com/index/long-horizon-models",
            summary="官方研究内容摘要",
            category="论文与研究",
            score=87,
            origins={"AI News Radar"},
        )
        result = deduplicate([hn, official])
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0].url, official.url)
        self.assertEqual(result[0].origins, {"AI News Radar", "agents-radar"})

    def test_parse_hn_table(self) -> None:
        markdown = """
| 标题 | 分数 | 评论 | 简要说明 |
| :--- | ---: | ---: | :--- |
| **A major AI launch** · [HN](https://news.ycombinator.com/item?id=1) | 900 | 300 | 很热门的新模型发布。 |
"""
        result = parse_agents_table("ai-hn", markdown)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0].title, "A major AI launch")
        self.assertGreater(result[0].score, 70)

    def test_select_top_keeps_both_origins(self) -> None:
        candidates = []
        for index in range(7):
            candidates.append(
                Candidate(
                    title=f"AI Radar {index}",
                    url=f"https://example.com/a/{index}",
                    summary="摘要",
                    category="模型与产品",
                    score=100 - index,
                    origins={"AI News Radar"},
                )
            )
        for index in range(6):
            candidates.append(
                Candidate(
                    title=f"Agents Radar {index}",
                    url=f"https://example.com/b/{index}",
                    summary="摘要",
                    category="开源与开发工具",
                    score=90 - index,
                    origins={"agents-radar"},
                )
            )
        selected = select_top(candidates, limit=10)
        self.assertEqual(len(selected), 10)
        self.assertGreaterEqual(sum("agents-radar" in item.origins for item in selected), 3)

    def test_category_rules(self) -> None:
        self.assertEqual(category_for("New MCP agent framework", "https://github.com/a/b"), "开源与开发工具")
        self.assertEqual(category_for("New alignment research paper", "https://arxiv.org/abs/1"), "论文与研究")

    def test_signature_is_stable(self) -> None:
        self.assertEqual(feishu_sign("1700000000", "secret"), feishu_sign("1700000000", "secret"))


if __name__ == "__main__":
    unittest.main()
