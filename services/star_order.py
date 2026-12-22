"""星订单整点播报：每天 xx:00 提醒一次，02:00~06:00 静默。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from astrbot.api import logger
from astrbot.api.event import MessageChain
from astrbot.api.message_components import Plain

CHINA_TZ = timezone(timedelta(hours=8))
KV_ON = "star_order_on"
KV_UMO = "star_order_umo"
KV_LAST = "star_order_last"

SILENT_HOURS = {2, 3, 4, 5, 6}
LOTTERY_SILENT_HOURS = {22, 23, 0, 1}
LOTTERY_HOUR = 21
MESSAGE = "【星订单】已刷新，快去看看有没有高价订单吧！"


def lottery_line(now: datetime) -> str:
    if now.hour == LOTTERY_HOUR:
        return "🎡 星空街市转盘抽奖已开始预组，21点10分准时开始！"
    hours = (LOTTERY_HOUR - now.hour) % 24
    return f"🎡 距离今晚星空街市转盘抽奖还有 {hours} 小时，今晚有空的快来报名啦！"


class StarOrderService:
    def __init__(self, plugin: Any) -> None:
        self.plugin = plugin

    async def _kv(self, key: str, default: Any) -> Any:
        value = await self.plugin.get_kv_data(key, default)
        return value if isinstance(value, type(default)) else default

    async def _put(self, key: str, value: Any) -> None:
        await self.plugin.put_kv_data(key, value)

    async def set_on(self, gid: str, enabled: bool) -> None:
        states = await self._kv(KV_ON, {})
        states[str(gid)] = bool(enabled)
        await self._put(KV_ON, states)

    async def is_on(self, gid: str) -> bool:
        return bool((await self._kv(KV_ON, {})).get(str(gid)))

    async def set_umo(self, gid: str, umo: str) -> None:
        data = await self._kv(KV_UMO, {})
        data[str(gid)] = str(umo)
        await self._put(KV_UMO, data)

    async def umo_of(self, gid: str) -> str:
        data = await self._kv(KV_UMO, {})
        value = str(data.get(str(gid)) or "")
        return value or f"aiocqhttp:GroupMessage:{gid}"

    async def tick(self) -> None:
        now = datetime.now(CHINA_TZ)
        if now.minute > 1:
            return
        # 02:00~06:00 整条不播；其余整点播星订单，22:00~01:00 只去掉抽奖倒计时那行。
        if now.hour in SILENT_HOURS:
            return
        stamp = now.strftime("%Y-%m-%d %H")
        with_lottery = now.hour not in LOTTERY_SILENT_HOURS
        states = await self._kv(KV_ON, {})
        lasts = await self._kv(KV_LAST, {})
        changed = False
        for gid, enabled in states.items():
            if not enabled or str(lasts.get(gid)) == stamp:
                continue
            text = MESSAGE + "\n" + lottery_line(now) if with_lottery else MESSAGE
            try:
                await self.plugin.context.send_message(
                    await self.umo_of(gid),
                    MessageChain([Plain(text)]),
                )
            except Exception:
                logger.warning("星订单播报发送失败：%s", gid, exc_info=True)
                continue
            lasts[str(gid)] = stamp
            changed = True
            logger.info("星订单播报：已发送 gid=%s %s", gid, stamp)
        if changed:
            await self._put(KV_LAST, lasts)
