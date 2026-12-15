"""资讯推送：米游社官方版区为主，官网补漏，渲染成一张长图发到订阅群。"""

from __future__ import annotations

import asyncio
import base64
import html
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
from astrbot.api import logger
from astrbot.api.event import MessageChain
from astrbot.api.message_components import Image, Plain

from .miyoushe import Miyoushe

CHINA_TZ = timezone(timedelta(hours=8))

KV_SUBS = "news_subs"
KV_SEEN = "news_seen"
KV_LAST = "news_last_at"


class NewsService:
    def __init__(self, plugin: Any, api: Miyoushe) -> None:
        self.plugin = plugin
        self.api = api

    @property
    def config(self) -> Any:
        return self.plugin.config

    def section(self) -> dict[str, Any]:
        value = self.config.get("news_push")
        return value if isinstance(value, dict) else {}

    def enabled(self) -> bool:
        return bool(self.section().get("enabled", True))

    async def subscriptions(self) -> list[str]:
        value = await self.plugin.get_kv_data(KV_SUBS, [])
        return [str(item) for item in value] if isinstance(value, list) else []

    async def _seen(self) -> list[str]:
        value = await self.plugin.get_kv_data(KV_SEEN, [])
        return [str(item) for item in value] if isinstance(value, list) else []

    # ------------------------------------------------------------ 抓取

    async def fetch_items(self, limit: int = 10) -> list[dict[str, Any]]:
        # 接口默认按热度返回，取少了会漏掉真正的最新条目，这里每个源多取一些再排序。
        fetch_size = max(limit, 10)
        async with httpx.AsyncClient(timeout=30.0, follow_redirects=True) as client:
            candidates: list[dict[str, Any]] = []
            try:
                posts = await self.api.forum_posts(client, page_size=fetch_size)
                candidates.extend(
                    {**post, "source": "米游社", "detail": True} for post in posts
                )
            except Exception:
                logger.warning("米游社版区抓取失败", exc_info=True)
            try:
                candidates.extend(
                    {**item, "source": "官网", "detail": False}
                    for item in await self.api.planet_news(client, page_size=fetch_size)
                )
            except Exception:
                logger.warning("官网资讯抓取失败", exc_info=True)

            candidates.sort(key=lambda item: int(item.get("created_at") or 0), reverse=True)
            items: list[dict[str, Any]] = []
            for candidate in candidates[: max(limit, 5)]:
                item = dict(candidate)
                need_detail = item.pop("detail", False)
                if need_detail:
                    detail: dict[str, Any] = {}
                    for attempt in range(3):
                        try:
                            detail = await self.api.post_full(client, item["id"])
                            if detail.get("content") and detail.get("title"):
                                break
                        except Exception:
                            logger.warning("帖子详情抓取失败：%s", item.get("id"), exc_info=True)
                        await asyncio.sleep(0.8 * (attempt + 1))
                    await asyncio.sleep(0.4)
                    item["title"] = detail.get("title") or item.get("title") or ""
                    item["cover"] = detail.get("cover") or item.get("cover") or ""
                    item["created_at"] = detail.get("created_at") or item.get("created_at") or 0
                    item["content"] = detail.get("content") or item.get("content") or ""
                    if not item["content"] and not item["title"] and not item["cover"]:
                        # 纯图片/无正文的帖子，抓不出内容，跳过，避免推空卡片。
                        logger.info("资讯：跳过无标题无正文的帖子 %s", item.get("id"))
                        continue
                    if not item["title"]:
                        item["title"] = "看图"
                items.append(item)
            items.sort(key=lambda item: int(item.get("created_at") or 0), reverse=True)
            return items

    # ------------------------------------------------------------ 渲染

    _font_cache: str = ""

    def _font_css(self) -> str:
        """字体转 base64 内嵌，避免 file:// 被渲染环境拦截。"""

        if not bool(self.section().get("embed_fonts", True)):
            # 远程 t2i 服务对超大 HTML 很敏感，关掉内嵌可显著减小请求体。
            return ""
        if NewsService._font_cache:
            return NewsService._font_cache
        root = Path(__file__).resolve().parent.parent / "Fonts"
        rules = []
        # 只用 75（正文）和 90（标题加粗），105 太重且体积大，标题靠字重模拟。
        mapping = [("75", 400), ("90", 700), ("90", 900)]
        for name, weight in mapping:
            chosen = None
            for extension, mime, fmt in (
                ("woff2", "font/woff2", "woff2"),
                ("ttf", "font/ttf", "truetype"),
            ):
                candidate = root / f"汉仪元隆黑-{name}.{extension}"
                if candidate.exists():
                    chosen = (candidate, mime, fmt)
                    break
            if not chosen:
                continue
            path, mime, fmt = chosen
            encoded = base64.b64encode(path.read_bytes()).decode("ascii")
            rules.append(
                f"@font-face{{font-family:'PlanetNote';font-weight:{weight};"
                f"src:url(data:{mime};base64,{encoded}) format('{fmt}');}}",
            )
        NewsService._font_cache = "".join(rules)
        return NewsService._font_cache

    def build_html(self, item: dict[str, Any]) -> str:
        content = item.get("content") or ""
        content = re.sub(
            r"<(style|script)[^>]*>.*?</\1>",
            " ",
            content,
            flags=re.IGNORECASE | re.DOTALL,
        )
        content = re.sub(r'style="[^"]*"', "", content)
        # 长图里不需要可点击链接，也不保留蓝色下划线。
        content = re.sub(
            r"<a\b[^>]*>(.*?)</a>",
            r"\1",
            content,
            flags=re.IGNORECASE | re.DOTALL,
        )
        content = re.sub(r"</?u\b[^>]*>", "", content, flags=re.IGNORECASE)
        content = re.sub(
            r"text-decoration\s*:\s*underline\s*;?",
            "",
            content,
            flags=re.IGNORECASE,
        )
        cover = item.get("cover") or ""
        # 官方常把头图同时放在封面和正文第一张，重复出现很丑：正文里同图就删掉正文那张。
        first_img = re.search(r"<img[^>]+src=[\"']([^\"']+)[\"']", content, re.IGNORECASE)
        if cover and first_img and first_img.group(1).split("?")[0] == cover.split("?")[0]:
            start, end = first_img.span()
            content = content[:start] + content[end:]
        cover_html = f"<img class='cover' src='{cover}'/>" if cover else ""
        when = ""
        if item.get("created_at"):
            when = datetime.fromtimestamp(
                item["created_at"],
                tz=CHINA_TZ,
            ).strftime("%Y-%m-%d %H:%M")
        title = html.escape(item.get("title") or "")
        return f"""<html><head><meta charset="utf-8"><style>
{self._font_css()}
html,body{{margin:0;padding:0;background:#E2DAC7;color:#5A4632;
 font-family:'PlanetNote','Microsoft YaHei',sans-serif;font-weight:400;}}
.card{{width:900px;padding:36px 44px;box-sizing:border-box;background:#E2DAC7;}}
.tag{{display:inline-block;padding:3px 12px;border-radius:4px;background:#5A4632;color:#E2DAC7;
 font-size:15px;font-weight:700;}}
h1{{font-size:36px;line-height:1.45;margin:16px 0 8px;font-weight:900;color:#3E2F20;}}
.time{{color:#6B5741;font-size:16px;font-weight:700;margin-bottom:18px;}}
.cover{{width:100%;border-radius:10px;display:block;}}
.sep{{border:none;border-top:2px solid rgba(90,70,50,0.35);margin:22px 0;}}
.content{{font-size:18px;line-height:1.95;font-weight:400;}}
.content img{{max-width:100%;height:auto;}}
.content p{{margin:10px 0;}}
.content strong{{font-weight:900;}}
.content a{{color:inherit;text-decoration:none;}}
.footer{{margin-top:26px;color:#7A664E;font-size:14px;font-weight:700;}}
</style></head><body><div class="card">
<span class="tag">{html.escape(item.get('source') or '米游社')}</span>
<h1>{title}</h1>
<div class="time">{when}</div>
{cover_html}
<hr class="sep"/>
<div class="content">{content}</div>
<div class="footer">XerPLANETBot · 星布谷地资讯</div>
</div></body></html>"""

    @staticmethod
    def _valid_image(path: str) -> bool:
        try:
            raw = open(path, "rb").read(16)
        except OSError:
            return False
        if len(raw) < 8:
            return False
        return raw[:3] == b"\xff\xd8\xff" or raw[:8] == b"\x89PNG\r\n\x1a\n"

    async def render(self, item: dict[str, Any]) -> str:
        template = self.build_html(item)
        return await self.plugin.html_render(
            template,
            {},
            return_url=False,
            options={"type": "png", "full_page": True},
        )

    # ------------------------------------------------------------ 推送

    async def push_once(self, test: bool = False, umo: str = "") -> int:
        subs = await self.subscriptions()
        if not subs and not test:
            return 0
        if not test:
            interval = int(self.section().get("interval_minutes", 15) or 15)
            last = float(await self.plugin.get_kv_data(KV_LAST, 0) or 0)
            now = datetime.now().timestamp()
            if now - last < interval * 60:
                return 0
            await self.plugin.put_kv_data(KV_LAST, now)
        seen = await self._seen()
        limit = 1 if test else int(self.section().get("max_items", 5) or 5)
        logger.info("资讯：开始抓取，limit=%d", limit)
        items = await self.fetch_items(limit=limit)
        logger.info("资讯：抓到 %d 条", len(items))
        # 测试永远推最新一条，不受已读记录影响。
        if test:
            fresh = items[:1]
        else:
            max_age = int(self.section().get("max_age_hours", 48) or 48)
            deadline = datetime.now().timestamp() - max_age * 3600
            fresh = [
                item
                for item in items
                if item["id"] not in seen
                and int(item.get("created_at") or 0) >= deadline
            ][:limit]
        if not fresh:
            return 0
        targets = subs if not test else ([umo] if umo else subs[:1])
        logger.info("资讯：准备渲染 %d 条，目标 %s", len(fresh), targets)
        for item in fresh:
            if not str(item.get("title") or "").strip():
                logger.warning("资讯：跳过无标题条目 %s", item.get("id"))
                continue
            image = ""
            has_body = bool(str(item.get("content") or "").strip())
            logger.info("资讯：开始渲染 %s（正文 %s）", item.get("id"), "有" if has_body else "空")
            if has_body or item.get("cover"):
                for attempt in (1, 2):
                    try:
                        image = await asyncio.wait_for(self.render(item), timeout=90)
                    except Exception:
                        logger.warning("资讯渲染失败：%s（第 %d 次）", item.get("id"), attempt, exc_info=True)
                        image = ""
                        continue
                    if self._valid_image(image):
                        logger.info("资讯：渲染完成 %s -> %s", item.get("id"), image)
                        break
                    logger.warning("资讯：渲染返回无效文件 %s（第 %d 次）", image, attempt)
                    image = ""
            header = self.header_text(item)
            logger.info(
                "资讯：推送 %s | %s | %s | %s",
                item.get("id"),
                item.get("source"),
                item.get("created_at"),
                item.get("title"),
            )
            link = "🔗 " + self.link(item)
            chain = MessageChain()
            chain.chain.append(Plain(header))
            if image:
                chain.chain.append(Image.fromFileSystem(image))
            chain.chain.append(Plain(link))
            delivered = False
            for umo in targets:
                for attempt in range(2):
                    try:
                        await self.plugin.context.send_message(umo, chain)
                        delivered = True
                        break
                    except Exception:
                        logger.warning(
                            "资讯推送失败：%s（第 %d 次）",
                            umo,
                            attempt + 1,
                            exc_info=True,
                        )
                        await asyncio.sleep(2)
            # 发送失败就不标记已读，下一轮会重试。
            if not test and delivered:
                seen.append(item["id"])
        if not test:
            await self.plugin.put_kv_data(KV_SEEN, seen[-200:])
        return len(fresh)

    @staticmethod
    def header_text(item: dict[str, Any]) -> str:
        source = item.get("source") or "米游社"
        text = f"📰 【{source}】{item.get('title') or ''}"
        created = int(item.get("created_at") or 0)
        if created:
            when = datetime.fromtimestamp(created, tz=CHINA_TZ).strftime("%m-%d %H:%M")
            text += f"\n🕐 {when}"
        return text

    @staticmethod
    def link(item: dict[str, Any]) -> str:
        item_id = str(item.get("id") or "")
        if item.get("source") == "官网":
            return "https://planet.mihoyo.com/news?detail=" + item_id.replace("planet-", "")
        return "https://www.miyoushe.com/planet/article/" + item_id

    @staticmethod
    def _title_key(title: str) -> str:
        return re.sub(r"[\s「」『』《》【】()（）:：,，!！?？]", "", title or "")

    async def latest(self, limit: int = 5) -> list[dict[str, Any]]:
        items = await self.fetch_items(limit=max(limit, 8))
        items.sort(key=lambda entry: int(entry.get("created_at") or 0), reverse=True)
        # 同一活动常在官网和米游社各发一次，按标题归一化去重。
        unique: list[dict[str, Any]] = []
        seen: set[str] = set()
        for item in items:
            key = self._title_key(str(item.get("title") or ""))
            if key and key in seen:
                continue
            if key:
                seen.add(key)
            unique.append(item)
        # 论坛列表里会混进置顶老帖，这里只保留最近 7 天的，避免 11 月的帖子混进来。
        deadline = datetime.now().timestamp() - 7 * 86400
        recent = [item for item in unique if int(item.get("created_at") or 0) >= deadline]
        return (recent or unique)[:limit]

    async def send_index(self, umo: str, index: int = 1) -> tuple[bool, str]:
        """拉一次列表、取第 index 条渲染发送，返回 (是否成功, 标题)。"""

        items = await self.latest(5)
        if index < 1 or index > len(items):
            return False, ""
        item = items[index - 1]
        image = ""
        if str(item.get("content") or "").strip() or item.get("cover"):
            try:
                image = await asyncio.wait_for(self.render(item), timeout=90)
            except Exception:
                logger.warning("资讯渲染失败：%s", item.get("id"), exc_info=True)
        logger.info(
            "资讯：预览推送 %s | %s | %s | %s",
            item.get("id"),
            item.get("source"),
            item.get("created_at"),
            item.get("title"),
        )
        chain = MessageChain()
        chain.chain.append(Plain(self.header_text(item)))
        if image:
            chain.chain.append(Image.fromFileSystem(image))
        chain.chain.append(Plain("🔗 " + self.link(item)))
        try:
            await self.plugin.context.send_message(umo, chain)
        except Exception:
            logger.warning("资讯推送失败：%s", umo, exc_info=True)
            return False, ""
        return True, str(item.get("title") or "")



