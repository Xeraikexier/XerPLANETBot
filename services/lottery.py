"""星空街市抽奖：每日报名、1~6 号分配与 21:00 预组、21:08 截止提醒。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from astrbot.api import logger
from astrbot.api.event import MessageChain
from astrbot.api.message_components import At, Plain

CHINA_TZ = timezone(timedelta(hours=8))
KV_STATE = "lottery_state"
KV_AUTO = "lottery_auto"
KV_UMO = "lottery_umo"
START_TEXT = "星空街市抽奖已开始预组，请在10分钟内自行点击【去找好友】前往星空街市参与活动。"
REMINDER_TEXT = "抽奖预组即将截止，即将单独邀请以上报名成员，抽奖将于21点10分准时开始。"
REMINDER_MINUTES = 8


class LotteryService:
    def __init__(self, plugin: Any) -> None:
        self.plugin = plugin

    # ------------------------------------------------------------ 配置

    def section(self) -> dict[str, Any]:
        value = self.plugin.config.get("lottery")
        return value if isinstance(value, dict) else {}

    def enabled(self) -> bool:
        return bool(self.section().get("enabled", True))

    def run_time(self) -> tuple[int, int]:
        hour = int(self.section().get("hour", 21) or 21)
        minute = int(self.section().get("minute", 0) or 0)
        return min(max(hour, 0), 23), min(max(minute, 0), 59)

    def slots(self) -> int:
        value = int(self.section().get("slots", 6) or 6)
        return min(max(value, 1), 20)

    # ------------------------------------------------------------ 存取

    @staticmethod
    def _today() -> str:
        return datetime.now(CHINA_TZ).date().isoformat()

    async def _states(self) -> dict[str, dict[str, Any]]:
        value = await self.plugin.get_kv_data(KV_STATE, {})
        return value if isinstance(value, dict) else {}

    async def _save_states(self, data: dict[str, dict[str, Any]]) -> None:
        await self.plugin.put_kv_data(KV_STATE, data)

    async def _autos(self) -> dict[str, list[dict[str, str]]]:
        value = await self.plugin.get_kv_data(KV_AUTO, {})
        return value if isinstance(value, dict) else {}

    async def _save_autos(self, data: dict[str, list[dict[str, str]]]) -> None:
        await self.plugin.put_kv_data(KV_AUTO, data)

    async def _state(self, gid: str) -> dict[str, Any]:
        states = await self._states()
        state = states.get(gid)
        today = self._today()
        if not isinstance(state, dict) or state.get("date") != today:
            auto = (await self._autos()).get(gid) or []
            entries = [
                {"qq": str(row.get("qq") or ""), "name": str(row.get("name") or "")}
                for row in auto
                if isinstance(row, dict) and row.get("qq")
            ]
            state = {
                "date": today,
                "on": bool(state.get("on")) if isinstance(state, dict) else False,
                "entries": entries,
                "pushed": "",
                "reminded": "",
            }
            states[gid] = state
            await self._save_states(states)
        state.setdefault("entries", [])
        state.setdefault("pushed", "")
        state.setdefault("reminded", "")
        return state

    # ------------------------------------------------------------ 编号

    def _number_of(self, index: int) -> int:
        return index % self.slots() + 1

    def _number_map(self, entries: list[dict[str, Any]]) -> dict[int, list[dict[str, Any]]]:
        buckets: dict[int, list[dict[str, Any]]] = {}
        for index, entry in enumerate(entries):
            buckets.setdefault(self._number_of(index), []).append(entry)
        return buckets

    # ------------------------------------------------------------ 报名

    async def join(
        self,
        gid: str,
        qq: str,
        name: str,
    ) -> dict[str, Any]:
        state = await self._state(gid)
        entries = state["entries"]
        for index, entry in enumerate(entries):
            if str(entry.get("qq")) == qq:
                return {"ok": False, "duplicate": True, "number": self._number_of(index)}
        entries.append({"qq": qq, "name": name})
        states = await self._states()
        states[gid] = state
        await self._save_states(states)
        return {
            "ok": True,
            "duplicate": False,
            "number": self._number_of(len(entries) - 1),
            "total": len(entries),
        }

    async def leave(self, gid: str, qq: str) -> bool:
        state = await self._state(gid)
        entries = state["entries"]
        kept = [entry for entry in entries if str(entry.get("qq")) != qq]
        if len(kept) == len(entries):
            return False
        state["entries"] = kept
        states = await self._states()
        states[gid] = state
        await self._save_states(states)
        return True

    async def auto_on(self, gid: str, qq: str, name: str) -> bool:
        autos = await self._autos()
        rows = autos.setdefault(gid, [])
        if any(str(row.get("qq")) == qq for row in rows):
            return False
        rows.append({"qq": qq, "name": name})
        await self._save_autos(autos)
        await self.join(gid, qq, name)
        return True

    async def auto_off(self, gid: str, qq: str) -> bool:
        autos = await self._autos()
        rows = autos.get(gid) or []
        kept = [row for row in rows if str(row.get("qq")) != qq]
        if len(kept) == len(rows):
            return False
        autos[gid] = kept
        await self._save_autos(autos)
        return True

    # ------------------------------------------------------------ 统计开关

    async def set_stats(self, gid: str, enabled: bool) -> None:
        state = await self._state(gid)
        state["on"] = enabled
        states = await self._states()
        states[gid] = state
        await self._save_states(states)

    async def stats_on(self, gid: str) -> bool:
        return bool((await self._state(gid)).get("on"))

    # ------------------------------------------------------------ 播报

    @staticmethod
    def _person_component(person: dict[str, Any]) -> Any:
        """尽量用真 @，拿不到 QQ 就退回昵称文本。"""

        qq = str(person.get("qq") or "").strip()
        name = str(person.get("name") or "").strip()
        if qq.isdigit() and qq != "0":
            try:
                return At(qq=qq, name=name or qq)
            except TypeError:
                return At(qq=qq)
        return Plain(name or qq or "?")

    def _build_message(
        self,
        entries: list[dict[str, Any]],
    ) -> MessageChain:
        chain = MessageChain()
        chain.chain.append(Plain("🪐星空街市抽奖🪐\n"))
        if not entries:
            chain.chain.append(Plain("今天没人报名，明天再来玩咯！"))
            return chain
        buckets = self._number_map(entries)
        for number in range(1, self.slots() + 1):
            people = buckets.get(number) or []
            chain.chain.append(Plain(f"{number}号："))
            if not people:
                chain.chain.append(Plain("~\n"))
                continue
            for index, person in enumerate(people):
                if index:
                    chain.chain.append(Plain(" "))
                chain.chain.append(self._person_component(person))
            chain.chain.append(Plain("\n"))
        chain.chain.append(Plain(START_TEXT))
        return chain

    def build_status_message(self, entries: list[dict[str, Any]]) -> list[Any]:
        """报名统计回复：带真 @ 的组件列表。"""

        parts: list[Any] = [Plain("🪐当前报名名单\n")]
        if not entries:
            parts.append(Plain("还没人报名呢~"))
            return parts
        buckets = self._number_map(entries)
        for number in range(1, self.slots() + 1):
            people = buckets.get(number) or []
            parts.append(Plain(f"{number}号："))
            if not people:
                parts.append(Plain("~\n"))
                continue
            for index, person in enumerate(people):
                if index:
                    parts.append(Plain(" "))
                parts.append(self._person_component(person))
            parts.append(Plain("\n"))
        parts.append(Plain(f"共 {len(entries)} 人"))
        return parts

    async def set_umo(self, gid: str, umo: str) -> None:
        data = await self.plugin.get_kv_data(KV_UMO, {})
        data = data if isinstance(data, dict) else {}
        data[str(gid)] = umo
        await self.plugin.put_kv_data(KV_UMO, data)

    async def umo_of(self, gid: str) -> str:
        data = await self.plugin.get_kv_data(KV_UMO, {})
        if isinstance(data, dict):
            value = str(data.get(str(gid)) or "")
            if value:
                return value
        return f"aiocqhttp:GroupMessage:{gid}"

    async def push_group(self, gid: str) -> bool:
        state = await self._state(gid)
        entries = state.get("entries") or []
        umo = await self.umo_of(gid)
        logger.info("抽奖播报：准备发送 gid=%s 人数=%s umo=%s", gid, len(entries), umo)
        chain = self._build_message(entries)
        if await self._send_via_onebot(gid, chain):
            logger.info("抽奖播报：已发送(OneBot) gid=%s", gid)
            return True
        try:
            await self.plugin.context.send_message(umo, chain)
        except Exception:
            logger.warning("抽奖播报发送失败：%s（%s）", gid, umo, exc_info=True)
            return False
        logger.info("抽奖播报：已发送 gid=%s", gid)
        return True

    async def push_test(self, gid: str, qq: str) -> bool:
        """只 @ 触发者本人的播报测试，不打扰其他报名成员。"""

        chain = MessageChain(
            [
                Plain("🧪 播报测试："),
                self._person_component({"qq": qq, "name": ""}),
                Plain(" 收到说明 @ 与 OneBot 通道都正常。"),
            ]
        )
        if await self._send_via_onebot(gid, chain):
            logger.info("播报测试：已发送 %s", qq)
            return True
        try:
            await self.plugin.context.send_message(await self.umo_of(gid), chain)
        except Exception:
            logger.warning("播报测试发送失败：%s", gid, exc_info=True)
            return False
        return True

    async def push_reminder(self, gid: str) -> bool:
        """21:08 的预组截止单独播报，不带 @ 名单。"""

        chain = MessageChain([Plain(REMINDER_TEXT)])
        logger.info("抽奖预组提醒：准备发送 gid=%s", gid)
        if await self._send_via_onebot(gid, chain):
            logger.info("抽奖预组提醒：已发送(OneBot) gid=%s", gid)
            return True
        try:
            await self.plugin.context.send_message(await self.umo_of(gid), chain)
        except Exception:
            logger.warning("抽奖预组提醒发送失败：%s", gid, exc_info=True)
            return False
        logger.info("抽奖预组提醒：已发送 gid=%s", gid)
        return True

    async def _send_via_onebot(self, gid: str, chain: MessageChain) -> bool:
        """走 OneBot 原生段发群消息，保证 @ 真的能提醒到人。"""

        try:
            platforms = self.plugin.context.platform_manager.platform_insts
        except Exception:
            return False
        for platform in platforms:
            try:
                meta = platform.meta()
                if "aiocqhttp" not in f"{meta.id} {meta.name}":
                    continue
                bot = getattr(platform, "bot", None)
                if bot is None:
                    continue
                segments = []
                summary = []
                for comp in chain.chain:
                    if isinstance(comp, Plain):
                        segments.append({"type": "text", "data": {"text": comp.text}})
                        summary.append(f"text({len(comp.text)})")
                    elif isinstance(comp, At):
                        segments.append({"type": "at", "data": {"qq": str(comp.qq)}})
                        summary.append(f"at({comp.qq})")
                if not segments:
                    return False
                logger.info("抽奖播报段：%s", " ".join(summary))
                resp = await bot.call_action("send_group_msg", group_id=int(gid), message=segments)
                logger.info("抽奖播报 OneBot 返回：%s", str(resp)[:200])
                return True
            except Exception:
                logger.warning("抽奖播报 OneBot 发送失败，改用通用发送", exc_info=True)
                continue
        return False

    async def tick(self) -> None:
        if not self.enabled():
            return
        hour, minute = self.run_time()
        now = datetime.now(CHINA_TZ)
        if now.hour != hour or now.minute < minute:
            return
        base = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        reminder_at = base + timedelta(minutes=REMINDER_MINUTES)
        # 只在 21:08 这一分钟（及 21:09 的补发窗口）发截止提醒，
        # 避免插件在 21:00 之后重载时把早就口头的提醒又发一遍。
        reminder_due = reminder_at <= now < reminder_at + timedelta(minutes=2)
        states = await self._states()
        today = self._today()
        for gid in list(states.keys()):
            state = await self._state(gid)
            if not state.get("on"):
                logger.info("抽奖播报：群 %s 开关未开，跳过", gid)
                continue
            if state.get("pushed") != today:
                if await self.push_group(gid):
                    state["pushed"] = today
                    states[gid] = state
                    await self._save_states(states)
                else:
                    logger.warning("抽奖播报：群 %s 发送失败，稍后重试", gid)
            else:
                logger.info("抽奖播报：群 %s 今天的 21:00 播报已发过", gid)
            if reminder_due and state.get("reminded") != today:
                if state.get("pushed") != today:
                    logger.warning("抽奖预组提醒：群 %s 的 21:00 播报尚未成功，暂不单独提醒", gid)
                    continue
                entries = state.get("entries") or []
                if not entries:
                    state["reminded"] = today
                    states[gid] = state
                    await self._save_states(states)
                    continue
                if await self.push_reminder(gid):
                    state["reminded"] = today
                    states[gid] = state
                    await self._save_states(states)
                else:
                    logger.warning("抽奖预组提醒：群 %s 发送失败，稍后重试", gid)

    # ------------------------------------------------------------ 展示

    def format_status(self, entries: list[dict[str, Any]]) -> str:
        lines = ["🪐当前报名名单"]
        if not entries:
            lines.append("还没人报名呢~")
            return "\n".join(lines)
        buckets = self._number_map(entries)
        for number in range(1, self.slots() + 1):
            people = buckets.get(number) or []
            names = "、".join(str(person.get("name") or person.get("qq")) for person in people)
            lines.append(f"{number}号：{names or '~'}")
        lines.append(f"共 {len(entries)} 人")
        return "\n".join(lines)
