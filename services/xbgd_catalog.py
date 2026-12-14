"""星布谷地图鉴：星布工坊接口的拉取、解密与本地缓存。"""

from __future__ import annotations

import gzip
import hashlib
import json
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx
from astrbot.api import logger

API_BASE = "https://xbgd-api.gamefun66.com/api/xbgd/"
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"


class CatalogError(Exception):
    pass


def decrypt_payload(raw: bytes) -> dict[str, Any]:
    """按前端 CryptoUtil 的格式解开接口响应。"""

    if not raw:
        raise CatalogError("响应为空")
    key_len = raw[0]
    if key_len == 0 or len(raw) <= 1 + key_len + 16:
        raise CatalogError("响应格式不对")
    key = raw[1 : 1 + key_len].decode("utf-8", "replace")
    iv = raw[1 + key_len : 1 + key_len + 16]
    body = raw[1 + key_len + 16 :]
    aes_key = hashlib.sha256(key.encode("utf-8")).digest()
    try:
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

        cipher = Cipher(algorithms.AES(aes_key), modes.CBC(iv))
        decryptor = cipher.decryptor()
        plain = decryptor.update(body) + decryptor.finalize()
    except ImportError:
        from Crypto.Cipher import AES

        plain = AES.new(aes_key, AES.MODE_CBC, iv).decrypt(body)
    padding = plain[-1]
    if padding < 1 or padding > 16:
        raise CatalogError("填充不对")
    plain = plain[:-padding]
    data = gzip.decompress(plain)
    return json.loads(data.decode("utf-8"))


class XbgdCatalogService:
    def __init__(self, plugin: Any) -> None:
        self.plugin = plugin

    @property
    def root(self) -> Path:
        path = self.plugin.data_dir / "xbgd"
        path.mkdir(parents=True, exist_ok=True)
        return path

    @property
    def catalog_path(self) -> Path:
        return self.root / "catalog.json"

    @property
    def thumbs_dir(self) -> Path:
        path = self.root / "thumbs"
        path.mkdir(parents=True, exist_ok=True)
        return path

    # ------------------------------------------------------------ 缓存读取

    def _load_local(self) -> dict[str, Any] | None:
        path = self.catalog_path
        if not path.exists():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            logger.warning("图鉴缓存损坏，稍后重新拉取", exc_info=True)
            return None

    async def ensure_catalog(self, force: bool = False) -> tuple[dict[str, Any], bool]:
        """返回 (catalog, 是否有更新)。没有缓存或 force 时才联网。"""

        local = self._load_local()
        if local and not force:
            return local, False
        try:
            payload = await self._fetch_json("collections")
        except Exception as exc:
            if local:
                logger.warning("图鉴更新失败，沿用本地缓存：%s", exc)
                return local, False
            raise
        data = payload.get("data") or {}
        items = data.get("items") or []
        if not items:
            if local:
                return local, False
            raise CatalogError("接口没有返回条目")
        catalog = {
            "revision": str((payload.get("meta") or {}).get("revision") or ""),
            "fetched_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "items": items,
            "filters": data.get("filters") or {},
        }
        changed = True
        if local and local.get("revision") == catalog["revision"] and not force:
            changed = False
        else:
            self.catalog_path.write_text(
                json.dumps(catalog, ensure_ascii=False),
                encoding="utf-8",
            )
            logger.info(
                "图鉴缓存已更新：revision=%s 条目=%d 原始=%d 条",
                catalog["revision"],
                len(items),
                len(items),
            )
        return catalog, changed

    async def _fetch_json(self, path: str) -> dict[str, Any]:
        url = API_BASE + path
        headers = {"User-Agent": USER_AGENT, "X-Encrypt-Response": "true"}
        async with httpx.AsyncClient(timeout=40.0, follow_redirects=True) as client:
            response = await client.get(url, headers=headers)
            response.raise_for_status()
            raw = response.content
            logger.info("图鉴接口返回 %s：HTTP %s，%d 字节", path, response.status_code, len(raw))
            return decrypt_payload(raw)

    async def check_revision(self) -> tuple[str, str]:
        """返回 (本地版本, 线上版本)。"""

        local = self._load_local() or {}
        payload = await self._fetch_json("collections/summary")
        remote = str((payload.get("meta") or {}).get("revision") or "")
        return str(local.get("revision") or ""), remote

    # ------------------------------------------------------------ 搜索

    def items(self) -> list[dict[str, Any]]:
        catalog = self._load_local()
        if not catalog:
            return []
        return catalog.get("items") or []

    def search(self, query: str, limit: int = 10) -> list[dict[str, Any]]:
        keyword = str(query or "").strip().casefold()
        if not keyword:
            return []
        items = self.items()
        exact, prefix, contains = [], [], []
        for item in items:
            name = str(item.get("name") or "").strip()
            name_en = str(item.get("nameEn") or "").strip()
            low, low_en = name.casefold(), name_en.casefold()
            if not low and not low_en:
                continue
            if low == keyword or low_en == keyword:
                exact.append(item)
            elif low.startswith(keyword) or low_en.startswith(keyword):
                prefix.append(item)
            elif keyword in low or keyword in low_en:
                contains.append(item)
        return (exact + prefix + contains)[:limit]

    def find_by_name(self, name: str) -> dict[str, Any] | None:
        target = str(name or "").strip().casefold()
        if not target:
            return None
        items = self.items()
        for item in items:
            if str(item.get("name") or "").strip().casefold() == target:
                return item
        for item in items:
            low = str(item.get("name") or "").strip().casefold()
            if low and (target in low or low in target):
                return item
        return None

    def item_by_id(self, item_id: str) -> dict[str, Any] | None:
        target = str(item_id or "").strip()
        for item in self.items():
            if str(item.get("id")) == target:
                return item
        return None

    def subcategories(self, category: str = "") -> list[dict[str, Any]]:
        catalog = self._load_local() or {}
        filters = catalog.get("filters") or {}
        subs = filters.get("subcategories") or []
        if not category:
            return subs
        return [s for s in subs if s.get("parentCode") == category]

    def category_label(self, code: str) -> str:
        catalog = self._load_local() or {}
        for cat in (catalog.get("filters") or {}).get("categories") or []:
            if cat.get("code") == code:
                return str(cat.get("label") or code)
        return code or "其他"

    # ------------------------------------------------------------ 缩略图

    def thumb_path(self, item: dict[str, Any]) -> Path:
        key = hashlib.sha1(str(item.get("id") or item.get("name") or "").encode("utf-8")).hexdigest()
        return self.thumbs_dir / f"{key}.webp"

    async def ensure_thumb(self, item: dict[str, Any], client: httpx.AsyncClient | None = None) -> Path | None:
        url = str(item.get("imageUrl") or "").strip()
        if not url:
            return None
        path = self.thumb_path(item)
        if path.exists() and path.stat().st_size > 0:
            return path
        target = url
        sep = "&" if "?" in url else "?"
        target += f"{sep}x-oss-process=image/resize,w_200/format,webp"
        headers = {"User-Agent": USER_AGENT}
        try:
            if client is None:
                async with httpx.AsyncClient(timeout=20.0, follow_redirects=True) as own:
                    response = await own.get(target, headers=headers)
                    response.raise_for_status()
                    path.write_bytes(response.content)
            else:
                response = await client.get(target, headers=headers)
                response.raise_for_status()
                path.write_bytes(response.content)
        except Exception:
            logger.warning("图鉴缩略图下载失败：%s", item.get("name"), exc_info=True)
            return None
        return path

    async def preload_thumbs(self, concurrency: int = 8) -> dict[str, int]:
        """下载全部有效缩略图，返回统计。"""

        import asyncio

        catalog = self._load_local() or {}
        items = [it for it in catalog.get("items") or [] if it.get("imageUrl")]
        total = len(items)
        done = 0
        failed = 0
        skipped = 0
        semaphore = asyncio.Semaphore(concurrency)

        async with httpx.AsyncClient(timeout=20.0, follow_redirects=True) as client:
            async def worker(item):
                nonlocal done, failed, skipped
                async with semaphore:
                    path = self.thumb_path(item)
                    if path.exists() and path.stat().st_size > 0:
                        skipped += 1
                        return
                    result = await self.ensure_thumb(item, client)
                    if result:
                        done += 1
                    else:
                        failed += 1
                    if (done + failed) % 200 == 0:
                        logger.info(
                            "图鉴缩略图预下载进度：%d/%d（失败 %d）",
                            done + failed,
                            total,
                            failed,
                        )

            await asyncio.gather(*(worker(item) for item in items))

        logger.info(
            "图鉴缩略图预下载完成：新增 %d，跳过 %d，失败 %d，总计 %d",
            done,
            skipped,
            failed,
            total,
        )
        return {"total": total, "done": done, "skipped": skipped, "failed": failed}
