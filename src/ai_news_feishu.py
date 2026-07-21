from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import html
import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable


AI_NEWS_URL = "https://news.learnprompt.pro/data/daily-brief.json"
AGENTS_MANIFEST_URL = "https://duanyytop.github.io/agents-radar/manifest.json"
AGENTS_RAW_BASE = (
    "https://raw.githubusercontent.com/duanyytop/agents-radar/master/digests"
)
USER_AGENT = "ai-news-feishu/1.0 (+https://github.com/Goz1-star/ai-news-feishu)"
CATEGORY_ORDER = ("今日必看", "模型与产品", "开源与开发工具", "论文与研究", "行业动态")
CATEGORY_LIMITS = {
    "今日必看": 3,
    "模型与产品": 4,
    "开源与开发工具": 4,
    "论文与研究": 3,
    "行业动态": 3,
}
SHANGHAI_TZ = timezone(timedelta(hours=8), name="Asia/Shanghai")


@dataclass
class Candidate:
    title: str
    url: str
    summary: str
    category: str
    score: float
    origins: set[str] = field(default_factory=set)
    source: str = ""
    published_at: str = ""
    source_count: int = 1

    def as_dict(self) -> dict[str, Any]:
        return {
            "title": self.title,
            "url": self.url,
            "summary": self.summary,
            "category": self.category,
            "score": round(self.score, 1),
            "origins": sorted(self.origins),
            "source": self.source,
            "published_at": self.published_at,
            "source_count": self.source_count,
        }


def fetch_bytes(url: str, *, retries: int = 3, timeout: int = 25) -> bytes:
    request = urllib.request.Request(
        url,
        headers={"User-Agent": USER_AGENT, "Accept": "application/json,text/plain,*/*"},
    )
    last_error: Exception | None = None
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return response.read()
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_error = exc
            if attempt + 1 < retries:
                time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"无法读取上游数据：{url} ({last_error})")


def fetch_json(url: str) -> Any:
    return json.loads(fetch_bytes(url).decode("utf-8-sig"))


def fetch_text(url: str) -> str:
    return fetch_bytes(url).decode("utf-8-sig", errors="replace")


def clean_text(value: Any) -> str:
    if value is None:
        return ""
    text = html.unescape(str(value))
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"[`*_>#]", "", text)
    return re.sub(r"\s+", " ", text).strip()


def display_title(value: Any) -> str:
    title = clean_text(value)
    # AI News Radar often provides "中文 / English". Keep the concise Chinese side.
    if " / " in title:
        left, right = title.split(" / ", 1)
        if re.search(r"[\u4e00-\u9fff]", left):
            title = left
        elif len(right) < len(left):
            title = right
    return title[:120]


def truncate(value: Any, limit: int = 150) -> str:
    text = clean_text(value)
    if not text:
        return "请打开原文查看完整信息。"
    # Remove the common repeated first sentence emitted by upstream summaries.
    chunks = [part.strip() for part in re.split(r"(?<=[。！？.!?])\s+", text) if part.strip()]
    unique: list[str] = []
    for chunk in chunks:
        if not unique or chunk.casefold() != unique[-1].casefold():
            unique.append(chunk)
    text = " ".join(unique)
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def normalize_url(url: str) -> str:
    try:
        parsed = urllib.parse.urlsplit(url.strip())
        query = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
        query = [
            (key, value)
            for key, value in query
            if not key.lower().startswith("utm_")
            and key.lower() not in {"ref", "source", "campaign", "fbclid", "gclid"}
        ]
        host = parsed.netloc.lower().removeprefix("www.")
        path = parsed.path.rstrip("/") or "/"
        return urllib.parse.urlunsplit(
            (parsed.scheme.lower() or "https", host, path, urllib.parse.urlencode(query), "")
        )
    except ValueError:
        return url.strip()


def title_tokens(title: str) -> set[str]:
    text = display_title(title).casefold()
    latin = set(re.findall(r"[a-z0-9][a-z0-9.+-]{1,}", text))
    cjk = "".join(re.findall(r"[\u4e00-\u9fff]", text))
    cjk_tokens = {cjk[index : index + 2] for index in range(max(0, len(cjk) - 1))}
    return latin | cjk_tokens


def title_similarity(left: str, right: str) -> float:
    a, b = title_tokens(left), title_tokens(right)
    if not a or not b:
        return 0.0
    return len(a & b) / min(len(a), len(b))


def is_official_url(url: str) -> bool:
    host = urllib.parse.urlsplit(url).netloc.lower()
    official_hosts = (
        "openai.com",
        "anthropic.com",
        "deepmind.google",
        "blog.google",
        "github.com",
        "huggingface.co",
        "microsoft.com",
        "nvidia.com",
        "meta.com",
    )
    return any(host == item or host.endswith("." + item) for item in official_hosts)


def category_for(title: str, url: str = "", upstream: str = "") -> str:
    text = f"{title} {url} {upstream}".casefold()
    if upstream in {"ai-trending", "ai-cli", "ai-agents"} or any(
        key in text
        for key in (
            "github.com",
            "开源",
            "open source",
            "developer",
            "开发者",
            "framework",
            "框架",
            " cli",
            "mcp",
            "copilot",
            "code",
            "agent",
            "智能体",
        )
    ):
        return "开源与开发工具"
    if upstream == "ai-hf" or any(
        key in text
        for key in (
            "arxiv",
            "paper",
            "论文",
            "research",
            "研究",
            "benchmark",
            "评测",
            "alignment",
            "对齐",
            "huggingface.co",
        )
    ):
        return "论文与研究"
    if any(
        key in text
        for key in (
            "融资",
            "funding",
            "acquire",
            "收购",
            "政策",
            "policy",
            "监管",
            "regulation",
            "债务",
            "市场",
            "industry",
            "subscription",
            "订阅",
        )
    ):
        return "行业动态"
    return "模型与产品"


def candidates_from_ai_news(data: dict[str, Any]) -> list[Candidate]:
    candidates: list[Candidate] = []
    for item in data.get("items", []):
        primary = item.get("primary_item") or {}
        title = display_title(item.get("title") or primary.get("title_zh") or primary.get("title"))
        url = item.get("primary_url") or item.get("url") or primary.get("url")
        if not title or not url:
            continue
        reason = primary.get("recommend_reason_zh")
        summary = reason or primary.get("summary") or ""
        source_count = int(item.get("source_count") or 1)
        raw_score = float(item.get("importance_score") or item.get("score") or 0.5)
        score = raw_score * 100 + min(max(source_count - 1, 0), 4) * 1.8
        reasons = set(item.get("reasons") or [])
        if "official_source" in reasons or is_official_url(url):
            score += 3.0
        candidates.append(
            Candidate(
                title=title,
                url=normalize_url(url),
                summary=truncate(summary),
                category=category_for(title, url, str(item.get("category") or "")),
                score=min(100.0, score),
                origins={"AI News Radar"},
                source=clean_text(item.get("source") or primary.get("source") or "AI News Radar"),
                published_at=clean_text(item.get("latest_at") or item.get("earliest_at")),
                source_count=source_count,
            )
        )
    return candidates


LINK_RE = re.compile(r"\[([^\]]+)]\((https?://[^)]+)\)")


def parse_number(value: str) -> int:
    match = re.search(r"([\d,.]+)\s*([kKmM]?)", value.replace("+", ""))
    if not match:
        return 0
    number = float(match.group(1).replace(",", ""))
    suffix = match.group(2).lower()
    if suffix == "k":
        number *= 1_000
    elif suffix == "m":
        number *= 1_000_000
    return int(number)


def parse_agents_table(report: str, markdown: str, *, max_items: int = 10) -> list[Candidate]:
    results: list[Candidate] = []
    for line in markdown.splitlines():
        if not line.lstrip().startswith("|") or ":---" in line:
            continue
        links = LINK_RE.findall(line)
        if not links:
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        link_title, url = links[0]
        if report == "ai-hn":
            bold = re.search(r"\*\*(.+?)\*\*", cells[0])
            title = display_title(bold.group(1) if bold else link_title)
            points = parse_number(cells[1]) if len(cells) > 1 else 0
            comments = parse_number(cells[2]) if len(cells) > 2 else 0
            score = 45 + math.log10(points + 1) * 8 + math.log10(comments + 1) * 5
        elif report == "ai-trending":
            title = display_title(link_title)
            metric = cells[2] if len(cells) > 2 else ""
            growth_match = re.search(r"\+([\d,]+)", metric)
            growth = parse_number(growth_match.group(1)) if growth_match else 0
            total = parse_number(metric.split("(", 1)[0])
            score = 58 + math.log10(growth + 1) * 9 if growth else 52 + math.log10(total + 1) * 5
        elif report == "ai-hf":
            title = display_title(link_title)
            likes = parse_number(cells[2]) if len(cells) > 2 else 0
            downloads = parse_number(cells[3]) if len(cells) > 3 else 0
            score = 50 + math.log10(likes + 1) * 6 + math.log10(downloads + 1) * 3
        else:
            title = display_title(link_title)
            score = 65
        if not title or not url:
            continue
        summary = truncate(cells[-1] if len(cells) > 1 else "agents-radar 热门条目")
        results.append(
            Candidate(
                title=title,
                url=normalize_url(url),
                summary=summary,
                category=category_for(title, url, report),
                score=min(98.0, score),
                origins={"agents-radar"},
                source={
                    "ai-hn": "Hacker News",
                    "ai-trending": "GitHub Trending",
                    "ai-hf": "Hugging Face",
                }.get(report, "agents-radar"),
            )
        )
        if len(results) >= max_items:
            break
    return results


def parse_agents_web(markdown: str) -> list[Candidate]:
    results: list[Candidate] = []
    pattern = re.compile(r"\*\s+\*\*标题：\*\*\s+\[([^\]]+)]\((https?://[^)]+)\)")
    for title, url in pattern.findall(markdown):
        clean_title = display_title(title)
        results.append(
            Candidate(
                title=clean_title,
                url=normalize_url(url),
                summary="来自 OpenAI 或 Anthropic 官方内容追踪，请打开原文查看完整信息。",
                category=category_for(clean_title, url, "ai-web"),
                score=91.0,
                origins={"agents-radar"},
                source="官方内容追踪",
            )
        )
    return results[:6]


def candidates_from_agents_radar(manifest: dict[str, Any]) -> tuple[str, list[Candidate]]:
    dates = [entry.get("date", "") for entry in manifest.get("dates", []) if entry.get("date")]
    if not dates:
        raise RuntimeError("agents-radar manifest 中没有可用日期")
    latest = max(dates)
    candidates: list[Candidate] = []
    for report in ("ai-web", "ai-hn", "ai-trending", "ai-hf"):
        url = f"{AGENTS_RAW_BASE}/{latest}/{report}.md"
        try:
            markdown = fetch_text(url)
        except RuntimeError as exc:
            print(f"警告：跳过 {report}: {exc}", file=sys.stderr)
            continue
        if report == "ai-web":
            candidates.extend(parse_agents_web(markdown))
        else:
            candidates.extend(parse_agents_table(report, markdown))
    return latest, candidates


def duplicate_of(left: Candidate, right: Candidate) -> bool:
    if normalize_url(left.url) == normalize_url(right.url):
        return True
    similarity = title_similarity(left.title, right.title)
    return similarity >= 0.66


def better_url(candidate: Candidate, current: Candidate) -> bool:
    if is_official_url(candidate.url) != is_official_url(current.url):
        return is_official_url(candidate.url)
    if "news.ycombinator.com" in current.url and "news.ycombinator.com" not in candidate.url:
        return True
    return candidate.score > current.score + 5


def deduplicate(candidates: Iterable[Candidate]) -> list[Candidate]:
    merged: list[Candidate] = []
    for candidate in sorted(candidates, key=lambda item: item.score, reverse=True):
        match = next((item for item in merged if duplicate_of(candidate, item)), None)
        if match is None:
            merged.append(candidate)
            continue
        match.origins.update(candidate.origins)
        match.source_count = max(match.source_count, candidate.source_count) + 1
        match.score = min(100.0, max(match.score, candidate.score) + 2.5)
        if better_url(candidate, match):
            match.url = candidate.url
            match.title = candidate.title
            match.source = candidate.source
        if len(candidate.summary) > len(match.summary) and re.search(r"[\u4e00-\u9fff]", candidate.summary):
            match.summary = candidate.summary
    return sorted(merged, key=lambda item: item.score, reverse=True)


def select_top(candidates: list[Candidate], limit: int = 10) -> list[Candidate]:
    selected: list[Candidate] = []
    counts: dict[str, int] = {}
    for candidate in candidates:
        category = candidate.category if candidate.category in CATEGORY_LIMITS else "行业动态"
        if counts.get(category, 0) >= CATEGORY_LIMITS[category]:
            continue
        selected.append(candidate)
        counts[category] = counts.get(category, 0) + 1
        if len(selected) == limit:
            break

    # Category caps improve variety, but should never result in a short digest.
    if len(selected) < limit:
        selected.extend(item for item in candidates if item not in selected)
        selected = selected[:limit]

    minimums = {"AI News Radar": min(5, limit), "agents-radar": min(3, limit)}
    for origin, minimum in minimums.items():
        while sum(origin in item.origins for item in selected) < minimum:
            replacement = next(
                (
                    item
                    for item in candidates
                    if item not in selected and origin in item.origins
                ),
                None,
            )
            if replacement is None:
                break
            victim_index = next(
                (
                    index
                    for index in range(len(selected) - 1, -1, -1)
                    if origin not in selected[index].origins
                    and all(
                        other == origin
                        or other not in selected[index].origins
                        or sum(other in item.origins for item in selected) > other_min
                        for other, other_min in minimums.items()
                    )
                ),
                None,
            )
            if victim_index is None:
                break
            selected[victim_index] = replacement

    return sorted(selected, key=lambda item: item.score, reverse=True)[:limit]


def mark_headlines(items: list[Candidate]) -> None:
    # The three highest-ranked items form the compact "今日必看" section.
    for index, item in enumerate(items):
        if index < 3:
            item.category = "今日必看"


def feishu_sign(timestamp: str, secret: str) -> str:
    string_to_sign = f"{timestamp}\n{secret}"
    digest = hmac.new(string_to_sign.encode("utf-8"), digestmod=hashlib.sha256).digest()
    return base64.b64encode(digest).decode("utf-8")


def escape_lark(value: str) -> str:
    return value.replace("\\", "\\\\").replace("[", "\\[").replace("]", "\\]")


def build_feishu_payload(items: list[Candidate], secret: str = "") -> dict[str, Any]:
    now = datetime.now(SHANGHAI_TZ)
    elements: list[dict[str, Any]] = []
    grouped: dict[str, list[tuple[int, Candidate]]] = {category: [] for category in CATEGORY_ORDER}
    for index, item in enumerate(items, start=1):
        grouped.setdefault(item.category, []).append((index, item))

    icons = {
        "今日必看": "🔥",
        "模型与产品": "🚀",
        "开源与开发工具": "🛠️",
        "论文与研究": "📄",
        "行业动态": "💡",
    }
    for category in CATEGORY_ORDER:
        entries = grouped.get(category) or []
        if not entries:
            continue
        elements.append(
            {
                "tag": "div",
                "text": {
                    "tag": "lark_md",
                    "content": f"**{icons.get(category, '•')} {category}**",
                },
            }
        )
        for index, item in entries:
            origins = " + ".join(sorted(item.origins))
            title = escape_lark(item.title)
            summary = escape_lark(truncate(item.summary, 135))
            elements.append(
                {
                    "tag": "div",
                    "text": {
                        "tag": "lark_md",
                        "content": (
                            f"**{index}. {title}**\n"
                            f"{summary}\n"
                            f"<font color='grey'>热度 {item.score:.0f} · {origins}</font>  "
                            f"[查看原文]({item.url})"
                        ),
                    },
                }
            )
        elements.append({"tag": "hr"})

    if elements and elements[-1].get("tag") == "hr":
        elements.pop()
    elements.append(
        {
            "tag": "note",
            "elements": [
                {
                    "tag": "plain_text",
                    "content": "来源：AI News Radar、agents-radar。重要信息请以原始链接为准。",
                }
            ],
        }
    )

    payload: dict[str, Any] = {
        "msg_type": "interactive",
        "card": {
            "config": {"wide_screen_mode": True, "enable_forward": True},
            "header": {
                "template": "blue",
                "title": {
                    "tag": "plain_text",
                    "content": f"AI 每日热门｜{now:%Y-%m-%d}",
                },
                "subtitle": {"tag": "plain_text", "content": "今日精选 10 条"},
            },
            "elements": elements,
        },
    }
    if secret:
        timestamp = str(int(time.time()))
        payload["timestamp"] = timestamp
        payload["sign"] = feishu_sign(timestamp, secret)
    return payload


def post_feishu(webhook: str, payload: dict[str, Any]) -> dict[str, Any]:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    if len(body) > 30_000:
        raise RuntimeError(f"飞书消息过长：{len(body)} bytes")
    request = urllib.request.Request(
        webhook,
        data=body,
        headers={"Content-Type": "application/json; charset=utf-8", "User-Agent": USER_AGENT},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=25) as response:
            result = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"飞书 HTTP {exc.code}: {detail}") from exc
    if result.get("code") not in (None, 0) or result.get("StatusCode") not in (None, 0):
        raise RuntimeError(f"飞书拒绝消息：{json.dumps(result, ensure_ascii=False)}")
    return result


def collect(limit: int = 10) -> tuple[list[Candidate], dict[str, Any]]:
    ai_data = fetch_json(AI_NEWS_URL)
    manifest = fetch_json(AGENTS_MANIFEST_URL)
    agents_date, agents_candidates = candidates_from_agents_radar(manifest)
    ai_candidates = candidates_from_ai_news(ai_data)
    merged = deduplicate([*ai_candidates, *agents_candidates])
    selected = select_top(merged, limit=limit)
    mark_headlines(selected)
    metadata = {
        "generated_at": datetime.now(SHANGHAI_TZ).isoformat(),
        "ai_news_generated_at": ai_data.get("generated_at"),
        "agents_radar_date": agents_date,
        "candidate_count": len(ai_candidates) + len(agents_candidates),
        "deduplicated_count": len(merged),
    }
    return selected, metadata


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="聚合每日热门 AI 新闻并推送到飞书")
    parser.add_argument("--dry-run", action="store_true", help="只生成结果，不发送飞书")
    parser.add_argument("--limit", type=int, default=10, help="推送条目数，默认 10")
    parser.add_argument("--output", type=Path, help="将调试结果写入 JSON 文件")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if not 1 <= args.limit <= 15:
        raise SystemExit("--limit 必须在 1 到 15 之间")

    items, metadata = collect(limit=args.limit)
    if len(items) < args.limit:
        raise RuntimeError(f"只获取到 {len(items)} 条有效新闻，低于要求的 {args.limit} 条")

    output = {**metadata, "items": [item.as_dict() for item in items]}
    rendered = json.dumps(output, ensure_ascii=False, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)

    if args.dry_run:
        print("DRY_RUN_OK：已生成日报，未发送飞书。", file=sys.stderr)
        return 0

    webhook = os.environ.get("FEISHU_WEBHOOK", "").strip()
    secret = os.environ.get("FEISHU_SECRET", "").strip()
    if not webhook:
        raise RuntimeError("缺少环境变量 FEISHU_WEBHOOK")
    if not webhook.startswith("https://open.feishu.cn/open-apis/bot/v2/hook/"):
        raise RuntimeError("FEISHU_WEBHOOK 不是飞书 V2 自定义机器人地址")
    payload = build_feishu_payload(items, secret=secret)
    result = post_feishu(webhook, payload)
    print(f"FEISHU_PUSH_OK：{json.dumps(result, ensure_ascii=False)}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:  # noqa: BLE001 - surface actionable workflow errors
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
