"""格连市场：关键词登记星空码、失效反馈与每日市场。"""

from __future__ import annotations

import re
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from astrbot.api import logger
from astrbot.api.event import MessageChain
from astrbot.api.message_components import Plain

CHINA_TZ = timezone(timedelta(hours=8))
KV_MARKET = "market_items"
KV_DAILY = "daily_market"
KV_BIND = "market_bind"
KV_NOTIFY = "daily_market_notify"
KV_RESET = "daily_market_reset"

MAX_CODES = 3
CODE_PATTERN = re.compile(r"^[A-Za-z0-9]{8}$")
UID_PATTERN = re.compile(r"^\d{9}$")


class MarketService:
    def __init__(self, plugin: Any) -> None:
        self.plugin = plugin

    # ------------------------------------------------------------ 存取

    @staticmethod
    def _today() -> str:
        return datetime.now(CHINA_TZ).date().isoformat()

    async def items(self) -> dict[str, list[str]]:
        value = await self.plugin.get_kv_data(KV_MARKET, {})
        if not isinstance(value, dict):
            return {}
        return {
            str(key): [str(code) for code in rows]
            for key, rows in value.items()
            if isinstance(rows, list)
        }

    async def _save_items(self, data: dict[str, list[str]]) -> None:
        await self.plugin.put_kv_data(KV_MARKET, data)

    async def binds(self) -> dict[str, dict[str, str]]:
        value = await self.plugin.get_kv_data(KV_BIND, {})
        return value if isinstance(value, dict) else {}

    async def _save_binds(self, data: dict[str, dict[str, str]]) -> None:
        await self.plugin.put_kv_data(KV_BIND, data)

    async def daily(self) -> dict[str, Any]:
        value = await self.plugin.get_kv_data(KV_DAILY, {})
        today = self._today()
        if not isinstance(value, dict) or value.get("date") != today:
            value = {"date": today, "entries": []}
            await self.plugin.put_kv_data(KV_DAILY, value)
        if not isinstance(value.get("entries"), list):
            value["entries"] = []
        return value

    async def _save_daily(self, data: dict[str, Any]) -> None:
        await self.plugin.put_kv_data(KV_DAILY, data)

    # ------------------------------------------------------------ 市场

    async def register(self, keyword: str, code: str) -> str:
        data = await self.items()
        rows = data.setdefault(keyword, [])
        if code in rows:
            return "dup"
        if len(rows) >= MAX_CODES:
            return "full"
        rows.append(code)
        await self._save_items(data)
        return "ok"

    async def query(self, keyword: str) -> list[str]:
        return (await self.items()).get(keyword, [])

    async def feedback(self, keyword: str, code: str) -> bool:
        data = await self.items()
        rows = data.get(keyword)
        if not rows or code not in rows:
            return False
        rows.remove(code)
        if not rows:
            data.pop(keyword, None)
        await self._save_items(data)
        return True

    async def list_items(self) -> dict[str, list[str]]:
        return await self.items()

    async def remove(self, keyword: str) -> bool:
        data = await self.items()
        if keyword not in data:
            return False
        data.pop(keyword, None)
        await self._save_items(data)
        return True

    # ------------------------------------------------------------ 绑定

    async def bind(self, qq: str, value: str) -> str:
        text = value.strip()
        if UID_PATTERN.match(text):
            field = "uid"
        elif CODE_PATTERN.match(text):
            field = "code"
        else:
            return "格式不对：UID 是 9 位数字，星空码是 8 位字母数字混合。"
        data = await self.binds()
        row = data.setdefault(str(qq), {})
        row[field] = text
        await self._save_binds(data)
        return f"ok:{field}"

    async def unbind(self, qq: str, kind: str = "") -> dict[str, bool]:
        data = await self.binds()
        row = data.get(str(qq))
        if not row:
            return {}
        removed: dict[str, bool] = {}
        if not kind:
            removed = {"uid": bool(row.pop("uid", "")), "code": bool(row.pop("code", ""))}
        elif kind == "uid" and row.pop("uid", ""):
            removed = {"uid": True}
        elif kind == "code" and row.pop("code", ""):
            removed = {"code": True}
        if not any(removed.values()):
            return removed
        if row:
            data[str(qq)] = row
        else:
            data.pop(str(qq), None)
        await self._save_binds(data)
        return removed

    async def bind_of(self, qq: str) -> dict[str, str]:
        return (await self.binds()).get(str(qq)) or {}

    # ------------------------------------------------------------ 每日市场

    async def daily_set(
        self,
        qq: str,
        name: str,
        content: str,
        images: list[str],
        composed: str,
    ) -> dict[str, Any] | str:
        bind = await self.bind_of(qq)
        code = str(bind.get("code") or "")
        if not code:
            return "还没绑定星空码，先发 /pl 绑定 <星空码>。"
        data = await self.daily()
        entries = data["entries"]
        for entry in entries:
            if str(entry.get("qq")) == str(qq):
                entry.update(
                    {
                        "name": name,
                        "content": content.strip(),
                        "images": images,
                        "composed": composed,
                        "code": code,
                    },
                )
                await self._save_daily(data)
                return entry
        entry = {
            "seq": len(entries) + 1,
            "qq": str(qq),
            "name": name,
            "content": content.strip(),
            "code": code,
            "images": images,
            "composed": composed,
        }
        entries.append(entry)
        await self._save_daily(data)
        return entry

    async def daily_entries(self) -> list[dict[str, Any]]:
        data = await self.daily()
        return [entry for entry in data.get("entries") or [] if isinstance(entry, dict)]

    # ------------------------------------------------------------ 通知

    async def notify_groups(self) -> list[str]:
        value = await self.plugin.get_kv_data(KV_NOTIFY, [])
        return [str(item) for item in value] if isinstance(value, list) else []

    async def set_notify(self, umo: str, enabled: bool) -> None:
        groups = await self.notify_groups()
        if enabled and umo not in groups:
            groups.append(umo)
        if not enabled and umo in groups:
            groups.remove(umo)
        await self.plugin.put_kv_data(KV_NOTIFY, groups)

    async def tick(self) -> None:
        now = datetime.now(CHINA_TZ)
        if now.hour != 6 or now.minute != 0:
            return
        today = self._today()
        if await self.plugin.get_kv_data(KV_RESET, "") == today:
            return
        await self.plugin.put_kv_data(KV_RESET, today)
        data = await self.daily()
        previous = str(data.get("date") or "")
        data["entries"] = []
        await self._save_daily(data)
        if previous:
            folder = Path(getattr(self.plugin, "data_dir", "data")) / "daily_market" / previous
            if folder.exists():
                try:
                    shutil.rmtree(folder)
                except OSError:
                    logger.warning("每日市场图片清理失败：%s", folder, exc_info=True)
        message = "💰每日市场💰\n市场已重置，今天也可以开始登记啦！"
        for umo in await self.notify_groups():
            try:
                await self.plugin.context.send_message(
                    umo,
                    MessageChain([Plain(message)]),
                )
            except Exception:
                logger.warning("每日市场重置通知失败：%s", umo, exc_info=True)
