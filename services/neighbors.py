"""友邻系统：读取 data/neighbors.json，按日期轮换每日推荐礼物。"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from astrbot.api import logger
from astrbot.api.event import MessageChain
from astrbot.api.message_components import Plain

CHINA_TZ = timezone(timedelta(hours=8))
KV_GROUPS = "daily_groups"
KV_LAST = "daily_last_date"

DATA_PATH = Path(__file__).resolve().parent.parent / "data" / "neighbors.json"


class NeighborService:
    def __init__(self, plugin: Any) -> None:
        self.plugin = plugin

    @property
    def config(self) -> Any:
        return self.plugin.config

    def section(self) -> dict[str, Any]:
        value = self.config.get("daily")
        return value if isinstance(value, dict) else {}

    def enabled(self) -> bool:
        return bool(self.section().get("enabled", True))

    def run_time(self) -> tuple[int, int]:
        hour = int(self.section().get("hour", 9) or 9)
        minute = int(self.section().get("minute", 0) or 0)
        return min(max(hour, 0), 23), min(max(minute, 0), 59)

    # ------------------------------------------------------------ 数据

    def load(self) -> dict[str, dict[str, Any]]:
        try:
            raw = json.loads(DATA_PATH.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            logger.warning("友邻数据读取失败", exc_info=True)
            return {}
        return raw if isinstance(raw, dict) else {}

    def detail(self, name: str) -> dict[str, Any] | None:
        data = self.load()
        if name in data:
            return {"name": name, **data[name]}
        for key, value in data.items():
            if name and name in key:
                return {"name": key, **value}
        return None

    # ------------------------------------------------------------ 轮换

    @staticmethod
    def _offset(name: str) -> int:
        return sum(ord(ch) for ch in name) % 7

    def pick_gift(self, info: dict[str, Any], today: date) -> str:
        name = str(info.get("name") or "")
        gifts = info.get("gifts") or []
        if gifts:
            index = (today.toordinal() + self._offset(name)) % len(gifts)
            slot = gifts[index]
            options = slot if isinstance(slot, list) else [slot]
            options = [str(item) for item in options if item]
            if options:
                # 同一格里的多个选项是并列关系（随地区差分），不要随机挑一个。
                return " / ".join(options)
        likes = [str(item) for item in info.get("likes") or [] if item]
        if gifts or not likes:
            return ""
        index = (today.toordinal() + self._offset(name)) % len(likes)
        return likes[index]

    def daily_lines(self, today: date) -> list[str]:
        lines = [f"🌱 今天（{today.month} 月 {today.day} 日）送礼推荐"]
        for name, info in self.load().items():
            payload = {"name": name, **info}
            gift = self.pick_gift(payload, today)
            if gift:
                lines.append(f"{name}：{gift}")
        return lines

    # ------------------------------------------------------------ 群订阅

    async def groups(self) -> list[str]:
        value = await self.plugin.get_kv_data(KV_GROUPS, [])
        return [str(item) for item in value] if isinstance(value, list) else []

    async def set_groups(self, groups: list[str]) -> None:
        await self.plugin.put_kv_data(KV_GROUPS, groups)

    @staticmethod
    def game_date(now: datetime | None = None) -> date:
        """游戏日：每天 06:00 换日，零点到六点仍算前一天。"""

        current = now or datetime.now(CHINA_TZ)
        return (current - timedelta(hours=6)).date()

    async def tick(self) -> None:
        if not self.enabled():
            return
        hour, minute = self.run_time()
        now = datetime.now(CHINA_TZ)
        if now.hour != hour or now.minute != minute:
            return
        game_day = self.game_date(now)
        today = game_day.isoformat()
        if await self.plugin.get_kv_data(KV_LAST, "") == today:
            return
        await self.plugin.put_kv_data(KV_LAST, today)
        lines = self.daily_lines(game_day)
        if len(lines) <= 1:
            return
        text = "\n".join(lines)
        for umo in await self.groups():
            try:
                await self.plugin.context.send_message(
                    umo,
                    MessageChain([Plain(text)]),
                )
            except Exception:
                logger.warning("每日推荐发送失败：%s", umo, exc_info=True)
