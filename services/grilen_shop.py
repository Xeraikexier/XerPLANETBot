"""格连商店搜索：代理 xbgd.sanha2333.cn 的公开搜索接口。"""

from __future__ import annotations

from typing import Any

import httpx
from astrbot.api import logger

BASE_URL = "https://xbgd.sanha2333.cn/api/shop/shop/items"


class GrilenShopService:
    def __init__(self, plugin: Any) -> None:
        self.plugin = plugin

    async def search(
        self,
        keyword: str,
        limit: int = 5,
        exclude_codes: set[str] | None = None,
    ) -> dict[str, Any]:
        keyword = str(keyword or "").strip()
        if not keyword:
            return {"ok": False, "error": "关键词为空"}
        excluded = {str(c) for c in (exclude_codes or set()) if str(c)}
        params = {"search": keyword, "page": 1, "limit": max(limit * 8, 40)}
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
        seen: set[str] = set()
        for item in items:
            name = str(item.get("item_name") or "").strip()
            code = str(item.get("star_code") or "").strip()
            if not name or name in seen:
                continue
            if code and code in excluded:
                continue
            seen.add(name)
            rows.append(
                {
                    "name": name,
                    "code": code,
                    "price": item.get("price") or item.get("catalog_price"),
                    "count": item.get("item_count"),
                    "author": str(item.get("author_name") or "").strip(),
                    "status": str(item.get("status") or "").strip(),
                }
            )
            if len(rows) >= limit:
                break
        try:
            total = int(pagination.get("total") or 0)
        except (TypeError, ValueError):
            total = 0
        return {"ok": True, "rows": rows, "total": total}

    async def list_by_type(
        self,
        type_name: str,
        limit: int = 10,
        max_pages: int = 30,
        exclude_codes: set[str] | None = None,
    ) -> dict[str, Any]:
        """按分项（catalog_item_type）翻页筛选最近的商品，按名称去重。"""

        excluded = {str(c) for c in (exclude_codes or set()) if str(c)}
        type_name = str(type_name or "").strip()
        if not type_name:
            return {"ok": False, "error": "分项名为空"}
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
            "Accept": "application/json",
        }
        seen: set[str] = set()
        rows: list[dict[str, Any]] = []
        try:
            async with httpx.AsyncClient(timeout=20.0, follow_redirects=True) as client:
                for page in range(1, max_pages + 1):
                    response = await client.get(
                        BASE_URL,
                        params={"page": page, "limit": 100},
                        headers=headers,
                    )
                    response.raise_for_status()
                    items = ((response.json().get("data") or {}).get("items")) or []
                    if not items:
                        break
                    for item in items:
                        if str(item.get("catalog_item_type") or "").strip() != type_name:
                            continue
                        name = str(item.get("item_name") or "").strip()
                        code = str(item.get("star_code") or "").strip()
                        if not name or name in seen:
                            continue
                        if code and code in excluded:
                            continue
                        seen.add(name)
                        rows.append(
                            {
                                "name": name,
                                "code": code,
                                "price": item.get("price") or item.get("catalog_price"),
                                "count": item.get("item_count"),
                                "author": str(item.get("author_name") or "").strip(),
                            }
                        )
                        if len(rows) >= limit:
                            return {"ok": True, "rows": rows}
        except Exception:
            logger.warning("格连商店分项搜索失败：%s", type_name, exc_info=True)
            return {"ok": False, "error": "接口暂时连不上"}
        return {"ok": True, "rows": rows}
