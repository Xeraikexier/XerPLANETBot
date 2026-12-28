"""星订单整点播报：每天 xx:00 提醒一次，02:00~06:00 静默。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from astrbot.api import logger
from astrbot.api.event import MessageChain
from astrbot.api.message_components import Image, Plain

CHINA_TZ = timezone(timedelta(hours=8))
KV_ON = "star_order_on"
KV_UMO = "star_order_umo"
KV_LAST = "star_order_last"
KV_POSTER_LAST = "star_order_poster_last"
POSTER_PATH = Path(__file__).resolve().parent.parent / "images" / "跨年活动总览.png"
POSTER_START = datetime(2026, 12, 31, 7, 0, tzinfo=CHINA_TZ)
POSTER_END = datetime(2027, 1, 1, 2, 0, tzinfo=CHINA_TZ)

SILENT_HOURS = {2, 3, 4, 5, 6}
LOTTERY_SILENT_HOURS = {22, 23, 0, 1}
LOTTERY_HOUR = 21
MESSAGE = "【星订单】已刷新，快去看看有没有高价订单吧！"


def lottery_line(now: datetime) -> str:
    if now.hour == LOTTERY_HOUR:
        return "🎡 星空街市转盘抽奖开始啦！大家集合啦！"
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
        poster_due = POSTER_START <= now < POSTER_END
        states = await self._kv(KV_ON, {})
        lasts = await self._kv(KV_LAST, {})
        poster_lasts = await self._kv(KV_POSTER_LAST, {})
        changed = False
        poster_changed = False
        for gid, enabled in states.items():
            if not enabled:
                continue
            if str(lasts.get(gid)) != stamp:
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
            if (
                poster_due
                and str(poster_lasts.get(gid)) != stamp
                and str(lasts.get(gid)) == stamp
            ):
                if await self._send_poster(gid):
                    poster_lasts[str(gid)] = stamp
                    poster_changed = True
        if changed:
            await self._put(KV_LAST, lasts)
        if poster_changed:
            await self._put(KV_POSTER_LAST, poster_lasts)

    async def _send_poster(self, gid: str) -> bool:
        if not POSTER_PATH.is_file():
            logger.warning("星订单跨年图片不存在：%s", POSTER_PATH)
            return False
        try:
            await self.plugin.context.send_message(
                await self.umo_of(gid),
                MessageChain([Image.fromFileSystem(str(POSTER_PATH))]),
            )
        except Exception:
            logger.warning("星订单跨年图片发送失败：%s", gid, exc_info=True)
            return False
        logger.info("星订单跨年图片：已发送 gid=%s", gid)
        return True
