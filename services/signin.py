"""每日自动签到：串行执行，随机间隔，结果汇总发到开启的群。"""

from __future__ import annotations

import asyncio
import random
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
from astrbot.api import logger
from astrbot.api.event import MessageChain
from astrbot.api.message_components import Plain

from .miyoushe import Miyoushe

CHINA_TZ = timezone(timedelta(hours=8))
KV_BINDINGS = "bindings"
KV_GROUPS = "signin_groups"
KV_LAST = "signin_last_date"


class SigninService:
    def __init__(self, plugin: Any, api: Miyoushe) -> None:
        self.plugin = plugin
        self.api = api

    @property
    def config(self) -> Any:
        return self.plugin.config

    def section(self) -> dict[str, Any]:
        value = self.config.get("signin")
        return value if isinstance(value, dict) else {}

    def enabled(self) -> bool:
        return bool(self.section().get("enabled", True))

    def run_time(self) -> tuple[int, int]:
        hour = int(self.section().get("hour", 0) or 0)
        minute = int(self.section().get("minute", 10) or 10)
        return min(max(hour, 0), 23), min(max(minute, 0), 59)

    async def bindings(self) -> dict[str, list[dict[str, Any]]]:
        value = await self.plugin.get_kv_data(KV_BINDINGS, {})
        return value if isinstance(value, dict) else {}

    async def groups(self) -> list[str]:
        value = await self.plugin.get_kv_data(KV_GROUPS, [])
        return [str(item) for item in value] if isinstance(value, list) else []

    async def set_groups(self, groups: list[str]) -> None:
        await self.plugin.put_kv_data(KV_GROUPS, groups)

    async def run_all(self, notify: bool = True) -> dict[str, int]:
        users = await self.bindings()
        total_users = sum(1 for rows in users.values() if rows)
        total_accounts = sum(len(rows) for rows in users.values())
        ok = 0
        failed = 0
        async with httpx.AsyncClient(timeout=30.0, follow_redirects=True) as client:
            for rows in users.values():
                for row in rows:
                    cookie = Miyoushe.build_cookie(
                        str(row.get("stuid") or ""),
                        str(row.get("stoken") or ""),
                        str(row.get("mid") or ""),
                    )
                    try:
                        success, message = await self.api.sign_in(client, cookie)
                    except Exception:
                        success, message = False, "请求异常"
                        logger.warning("米游社签到请求失败", exc_info=True)
                    if success:
                        ok += 1
                    else:
                        failed += 1
                        logger.warning("米游社签到失败：%s", message)
                    await asyncio.sleep(random.uniform(5, 15))

        summary = (
            "米游社自动签到已执行\n"
            f"用户数：{total_users}\n"
            f"账号数：{total_accounts}\n"
            f"成功数：{ok}\n"
            f"失败数：{failed}"
        )
        if notify:
            for umo in await self.groups():
                try:
                    await self.plugin.context.send_message(
                        umo,
                        MessageChain([Plain(summary)]),
                    )
                except Exception:
                    logger.warning("签到汇总发送失败：%s", umo, exc_info=True)
        return {
            "users": total_users,
            "accounts": total_accounts,
            "ok": ok,
            "failed": failed,
        }

    async def tick(self) -> None:
        if not self.enabled():
            return
        hour, minute = self.run_time()
        now = datetime.now(CHINA_TZ)
        if now.hour != hour or now.minute != minute:
            return
        today = now.date().isoformat()
        if await self.plugin.get_kv_data(KV_LAST, "") == today:
            return
        await self.plugin.put_kv_data(KV_LAST, today)
        logger.info("开始执行米游社每日签到")
        await self.run_all()
