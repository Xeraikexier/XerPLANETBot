"""格连商店搜索：代理 xbgd.sanha2333.cn 的公开搜索接口。"""

from __future__ import annotations

from typing import Any

import httpx
from astrbot.api import logger

BASE_URL = "https://xbgd.sanha2333.cn/api/shop/shop/items"


class GrilenShopService:
    def __init__(self, plugin: Any) -> None:
        self.plugin = plugin

    async def search(self, keyword: str, limit: int = 5) -> dict[str, Any]:
        keyword = str(keyword or "").strip()
        if not keyword:
            return {"ok": False, "error": "关键词为空"}
        params = {"search": keyword, "page": 1, "limit": max(1, min(limit, 10))}
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
            "Accept": "application/json",
        }
        try:
            async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
                response = await client.get(BASE_URL, params=params, headers=headers)
                response.raise_for_status()
                payload = response.json()
        except Exception:
            logger.warning("格连商店搜索失败：%s", keyword, exc_info=True)
            return {"ok": False, "error": "接口暂时连不上"}

        data = payload.get("data") or {}
        items = data.get("items") or []
        pagination = data.get("pagination") or {}
        rows = []
        for item in items:
            rows.append(
                {
                    "name": str(item.get("item_name") or "").strip(),
                    "code": str(item.get("star_code") or "").strip(),
                    "price": item.get("price") or item.get("catalog_price"),
                    "count": item.get("item_count"),
                    "author": str(item.get("author_name") or "").strip(),
                    "status": str(item.get("status") or "").strip(),
                }
            )
        try:
            total = int(pagination.get("total") or 0)
        except (TypeError, ValueError):
            total = 0
        return {"ok": True, "rows": rows, "total": total}
