"""XerPLANETBot · 星布谷地助手。"""

from __future__ import annotations

import asyncio
import inspect
import io
import random
import re
import time
from datetime import datetime, timedelta, timezone
from functools import wraps
from pathlib import Path
from typing import Any

import httpx
import qrcode
from astrbot.api import AstrBotConfig, logger
from astrbot.api.event import AstrMessageEvent, MessageChain, filter
from astrbot.api.message_components import At, Image, Plain
from astrbot.api.star import Context, Star, register

from .services import market_render
from .services.activity import ActivityService
from .services.grilen_shop import GrilenShopService
from .services.lottery import LotteryService
from .services.market import CODE_PATTERN, MarketService
from .services.miyoushe import Miyoushe
from .services.neighbors import NeighborService
from .services.news import KV_SUBS, NewsService
from .services.signin import KV_BINDINGS, SigninService
from .services.star_order import StarOrderService
from .services.card_render import CardRenderer
from .services.xbgd_catalog import XbgdCatalogService


def _log_action(plugin_label: str):
    """每条指令执行完补一条后台日志，方便追溯。"""

    def decorator(func):
        @wraps(func)
        async def wrapper(self, event, *args, **kwargs):
            started = time.monotonic()
            input_text = str(getattr(event, "message_str", "") or "")[:80]
            sender = str(event.get_sender_id()) if hasattr(event, "get_sender_id") else ""
            group = str(event.get_group_id()) if hasattr(event, "get_group_id") else ""
            count = 0
            failed = ""
            try:
                raw = func(self, event, *args, **kwargs)
                if inspect.isasyncgen(raw):
                    async for item in raw:
                        count += 1
                        yield item
                elif inspect.isawaitable(raw):
                    value = await raw
                    if value is not None:
                        count += 1
                        yield value
                elif raw is not None:
                    count += 1
                    yield raw
            except Exception as exc:
                failed = f"{type(exc).__name__}: {exc}"
                raise
            finally:
                logger.info(
                    "指令执行[%s] 用户=%s 群=%s 输入=%s 回复=%d条 耗时=%.2fs%s",
                    plugin_label,
                    sender or "-",
                    group or "-",
                    input_text or "-",
                    count,
                    time.monotonic() - started,
                    f" 出错={failed}" if failed else "",
                )

        return wrapper

    return decorator

CHINA_TZ = timezone(timedelta(hours=8))
MAX_ACCOUNTS = 5

IMAGE_ALIASES: dict[str, str] = {
    "小栖地": "小栖地",
    "礼物": "礼物",
    "赠礼": "礼物",
    "菜谱": "菜谱",
    "烹饪": "菜谱",
    "友邻房屋": "友邻房屋",
    "房屋升级": "友邻房屋",
    "鲜花": "鲜花图鉴",
    "鲜花图鉴": "鲜花图鉴",
    "杂交": "鲜花杂交",
    "鲜花杂交": "鲜花杂交",
    "成就": "成就",
    "菜谱食材": "食材",
    "食材": "食材",
    "问苗": "问苗",
    "星海": "星海",
    "星海探索": "星海",
    "果王": "焕彩果王",
    "焕彩果王": "焕彩果王",
    "日历": "日历",
    "活动日历": "日历",
}

HELP_TEXT = """🌱 星布谷地助手

状态
/pl status　查看版本、实例与后台循环状态

绑定
/pl 扫码绑定　用米游社 App 扫码绑定账号（60 秒内有效）
/pl 绑定列表　查看已绑定账号
/pl 删除账号 <序号>　解除对应账号绑定
签到
/pl 签到　立即给自己绑定的账号签到（含活动签到）
/pl 自动签到 on|off|status　开启/关闭/查看每日签到（管理员）
/pl 全量签到　立刻给所有绑定用户签到（管理员）
/pl 签到绑定 <Cookie>　绑定米游社网页 Cookie（建议私聊发，活动签到需要）
/pl 退出活动绑定　清除活动签到 Cookie

友邻
/pl 友邻　查看友邻名单与今日推荐
/pl 友邻 云果　查看该友邻的喜好与今天送什么
/pl daily on|off|status|test　每天 9:00 播报送礼推荐（管理员）

资讯
/pl news on|off|status|test|list [1-5]|doctor　资讯推送、预览与自检（管理员）

星空街市抽奖
/pl 抽奖报名　报名今天的抽奖
/pl 退出报名　退出今天的抽奖
/pl 自动报名　每天自动参加
/pl 退出自动报名　关闭自动报名
/pl 抽奖报名统计 on|off|status　抽奖播报开关与名单（管理员）
/pl 星订单播报 on|off|status　整点播报星订单刷新（02:00~06:00 静默，管理员）
/pl 格连商店 <道具名>　搜索格连商店的星空码与价格（也认 /pl 格连、/pl 商店）
/pl 格连 目录　格连商店分项目录图；/pl 格连 分项 <分项名> 看最近 10 件
/pl 格连 刷新　按上一次搜索/分项换一批星空码（跳过已展示过的）
/pl 格连 加入收藏 <关键词>　搜图鉴并列出候选；/pl 格连 收藏选择 <编号> 确认；/pl 格连 全部加入收藏　一次加入全部候选
/pl 格连 收藏列表　查看自己的收藏；/pl 格连 移除收藏 <编号或名字>
/pl 图鉴 更新　重拉图鉴缓存（管理员）；/pl 图鉴 预下载　下载全部缩略图（管理员）
/pl test at <QQ号>　测试 @ 是否能真的提醒（管理员）

格连市场
/pl 市场　查看市场帮助
/pl 市场登记 <关键词> <星空码>　登记一个购买节点
/pl 市场查询 <关键词>　查看该分项的星空码
/pl 市场反馈 <关键词> <星空码>　反馈该码失效
/pl 市场列表　查看已登记的分项
/pl 市场下架 <关键词>　删除分项（管理员）
/pl 绑定 <UID 或 星空码>　绑定自己的 9 位 UID 或 8 位星空码
/pl 解绑 [UID|星空码]　解绑（留空则全部解绑）
/pl 每日市场登记 【内容】 + 1～4 张图　登记今日市场（需绑定星空码）
/pl 每日市场　以合并转发查看今日成图
/pl 每日市场 on|off|status　6:00 重置通知开关（管理员）

图鉴
/pl 小栖地｜礼物｜菜谱｜鲜花图鉴｜友邻房屋｜成就｜食材｜问苗｜星海｜果王｜焕彩果王｜日历　发送对应图片
/pl 杂交 花名　发送该花的杂交图，支持简称（如 /pl 杂交 大花马）
/pl 杂交　查看现有杂交图列表

也支持 /星布谷地 前缀。"""

MARKET_HELP = """💰 格连市场

登记
/pl 市场登记 <关键词> [星空码]　不填则用自己绑定的星空码（每项最多 3 个）
/pl 市场查询 <关键词>　查看该分项的星空码
/pl 市场反馈 <关键词> <星空码>　反馈失效，直接移除
/pl 市场列表　查看所有分项
/pl 市场下架 <关键词>　删除分项（管理员）

绑定
/pl 绑定 <UID 或 星空码>　9 位数字记 UID，8 位字母数字记星空码
/pl 解绑 [UID|星空码]　留空则全部解绑

每日市场
/pl 每日市场登记 【内容】　登记今天的市场信息（需先绑定星空码）
/pl 每日市场　查看今日市场
/pl 每日市场 on|off|status　6:00 重置通知开关（管理员）"""


@register(
    "astrbot_plugin_xer_planetbot",
    "Xeraikexier",
    "星布谷地助手：扫码绑定、每日签到、资讯推送与图鉴",
    "1.7.14",
)
class PlanetBot(Star):
    def __init__(self, context: Context, config: AstrBotConfig) -> None:
        super().__init__(context)
        self.config = config
        self.api = Miyoushe(device_id=str(self._section("base", "device_id") or ""))
        self.news = NewsService(self, self.api)
        self.signin = SigninService(self, self.api)
        self.neighbors = NeighborService(self)
        self.lottery = LotteryService(self)
        self.activity = ActivityService(self, self.api)
        self.market = MarketService(self)
        self.star_order = StarOrderService(self)
        self.grilen_shop = GrilenShopService(self)
        self.xbgd = XbgdCatalogService(self)
        self.cards = CardRenderer(self)
        self._loop_task: asyncio.Task[None] | None = None
        self._instance_id = f"{id(self)}-{int(time.time())}"
        self._generation = f"{self._instance_id}-{time.time_ns()}"
        # 重载时先掐掉上一个实例挂在这个 Context 上的任务，避免新旧同时跑。
        previous = getattr(context, "_xer_planet_loop", None)
        if isinstance(previous, asyncio.Task) and not previous.done():
            previous.cancel()
            logger.info("已取消上一个 XerPLANETBot 后台任务")
        logger.info("XerPLANETBot 已加载，版本 %s", self._version())
        # 插件加载即启动后台循环，避免重载后必须等一条指令才开始计时。
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is not None:
            self._loop_task = running.create_task(self._loop())
            context._xer_planet_loop = self._loop_task

    @staticmethod
    def _version() -> str:
        path = Path(__file__).resolve().parent / "metadata.yaml"
        try:
            match = re.search(r"^version:\s*(\S+)", path.read_text(encoding="utf-8"), re.M)
        except OSError:
            return "unknown"
        return match.group(1) if match else "unknown"

    # ------------------------------------------------------------ 基础

    def _section(self, name: str, key: str = "") -> Any:
        value = self.config.get(name)
        if not isinstance(value, dict):
            return None
        return value.get(key) if key else value

    @property
    def data_dir(self) -> Path:
        return Path(getattr(self, "plugin_data_dir", "") or "data")

    async def _bindings(self) -> dict[str, list[dict[str, Any]]]:
        value = await self.get_kv_data(KV_BINDINGS, {})
        if not isinstance(value, dict):
            return {}
        # 同一个人重复扫同一个号时只保留一条，避免签到和列表重复。
        cleaned: dict[str, list[dict[str, Any]]] = {}
        for qq, rows in value.items():
            seen: set[str] = set()
            unique: list[dict[str, Any]] = []
            for row in rows if isinstance(rows, list) else []:
                uid = str(row.get("stuid") or "")
                if uid and uid in seen:
                    continue
                if uid:
                    seen.add(uid)
                unique.append(row)
            cleaned[str(qq)] = unique
        return cleaned

    async def _save_bindings(self, data: dict[str, list[dict[str, Any]]]) -> None:
        await self.put_kv_data(KV_BINDINGS, data)

    def _start_loop(self) -> None:
        if self._loop_task and not self._loop_task.done():
            return
        try:
            self._loop_task = asyncio.create_task(self._loop())
            self.context._xer_planet_loop = self._loop_task
        except RuntimeError:
            self._loop_task = None

    def _save_config(self) -> None:
        try:
            self.config.save_config()
        except Exception:
            logger.debug("配置保存失败", exc_info=True)

    async def terminate(self) -> None:
        """插件重载/关闭时取消后台任务，避免旧实例继续推送。"""

        if self._loop_task and not self._loop_task.done():
            self._loop_task.cancel()
            logger.info("XerPLANETBot 后台任务已取消")

    async def _is_active_owner(self) -> bool:
        """用「代号」判断是否还有别的实例在跑：新实例写入新代号，旧循环下一轮自行退出。"""

        current = str(await self.get_kv_data("loop_gen", "") or "")
        if current and current != self._generation:
            logger.info("检测到新实例已接管，本实例后台循环退出")
            return False
        await self.put_kv_data(
            "loop_owner",
            {"id": self._instance_id, "ts": datetime.now(CHINA_TZ).timestamp()},
        )
        return True

    async def _loop(self) -> None:
        # 新循环启动即接管代号，旧实例的循环会在下一轮发现代号变了并退出。
        await self.put_kv_data("loop_gen", self._generation)
        logger.info("后台循环启动：%s", self._generation)
        while True:
            if not await self._is_active_owner():
                return
            # 整点播报优先，避免被资讯抓取等耗时任务拖到 x:01 之后。
            try:
                await self.lottery.tick()
            except Exception:
                logger.warning("抽奖播报调度异常", exc_info=True)
            try:
                await self.star_order.tick()
            except Exception:
                logger.warning("星订单播报调度异常", exc_info=True)
            try:
                await self.signin.tick()
            except Exception:
                logger.warning("签到调度异常", exc_info=True)
            try:
                await self.neighbors.tick()
            except Exception:
                logger.warning("每日推荐调度异常", exc_info=True)
            try:
                if self.news.enabled():
                    await self.news.push_once()
            except Exception:
                logger.warning("资讯调度异常", exc_info=True)
            try:
                await self.market.tick()
            except Exception:
                logger.warning("每日市场重置异常", exc_info=True)
            # 对齐到下一分钟的第 0.3 秒，保证 x:00 的播报不漂移。
            now = datetime.now(CHINA_TZ)
            await asyncio.sleep(max(1.0, 60.3 - now.second))

    # ------------------------------------------------------------ 指令入口

    @filter.command("pl", alias={"星布谷地"})
    @_log_action("星布谷地")
    async def planet(self, event: AstrMessageEvent):
        self._start_loop()
        text = str(event.message_str or "").strip()
        parts = text.split(maxsplit=1)
        body = parts[1].strip() if len(parts) > 1 else ""
        action, _, argument = body.partition(" ")
        action = action.strip()
        argument = argument.strip()

        if not action or action in {"help", "帮助", "菜单"}:
            yield event.plain_result(HELP_TEXT)
            return

        if action in {"扫码绑定", "扫码", "扫码登录"}:
            async for result in self._bind(event):
                yield result
            return

        if action in {"绑定列表", "列表"}:
            yield event.plain_result(await self._list(event))
            return

        if action == "市场":
            if not argument:
                yield event.plain_result(MARKET_HELP)
                return
            action, _, argument = argument.partition(" ")
            action = action.strip()
            argument = argument.strip()

        if action in {"市场登记", "登记"}:
            yield event.plain_result(await self._market_register(event, argument))
            return

        if action in {"市场查询", "查询"}:
            yield event.plain_result(await self._market_query(argument))
            return

        if action in {"市场反馈", "反馈"}:
            yield event.plain_result(await self._market_feedback(argument))
            return

        if action in {"市场列表", "市场全部"}:
            yield event.plain_result(await self._market_list())
            return

        if action in {"市场下架", "下架"}:
            yield event.plain_result(await self._market_remove(event, argument))
            return

        if action == "绑定":
            yield event.plain_result(await self._market_bind(event, argument))
            return

        if action == "解绑":
            yield event.plain_result(await self._market_unbind(event, argument))
            return

        if action in {"每日市场登记", "每日登记"}:
            yield event.plain_result(await self._daily_market_add(event, argument))
            return

        if action == "每日市场":
            if argument.strip().lower() in {"on", "off", "status"}:
                yield event.plain_result(await self._daily_market_notify(event, argument))
                return
            for result in await self._daily_market_view(event):
                yield result
            return

        if action in {"删除账号", "解绑账号", "删除"}:
            yield event.plain_result(await self._remove(event, argument))
            return

        if action in {"活动绑定", "绑定活动", "绑定ck", "签到绑定", "绑定签到"}:
            yield event.plain_result(await self._bind_activity(event, argument))
            return

        if action in {"退出活动绑定", "解绑活动"}:
            yield event.plain_result(await self._unbind_activity(event))
            return

        if action in {"全量签到", "全员签到", "全部签到"}:
            yield event.plain_result(await self._sign_all(event))
            return

        if action in {"抽奖报名", "报名", "参加抽奖"}:
            yield event.plain_result(await self._lottery_join(event))
            return

        if action in {"退出报名", "取消报名"}:
            yield event.plain_result(await self._lottery_leave(event))
            return

        if action == "自动报名":
            yield event.plain_result(await self._lottery_auto(event, True))
            return

        if action in {"退出自动报名", "取消自动报名"}:
            yield event.plain_result(await self._lottery_auto(event, False))
            return

        if action in {"test", "测试"}:
            result = await self._test_command(event, argument)
            if isinstance(result, list):
                yield event.chain_result(result)
            else:
                yield event.plain_result(result)
            return

        if action == "图鉴" or action.startswith("图鉴"):
            sub = (action[2:].strip() + " " + argument).strip()
            if not event.is_admin():
                yield event.plain_result("❌ 图鉴更新指令仅管理员可用。")
                return
            yield event.plain_result(await self._catalog_admin(sub))
            return

        if action.startswith("格连") or action.startswith("商店"):
            keyword = argument.strip()
            for prefix in ("格连商店", "格连", "商店"):
                if action.startswith(prefix):
                    rest = action[len(prefix):].strip()
                    if rest:
                        keyword = (rest + " " + keyword).strip()
                    break
            if keyword == "目录":
                catalog = Path(__file__).resolve().parent / "images" / "格连目录" / "格连目录-01.png"
                if catalog.exists():
                    yield event.image_result(str(catalog))
                else:
                    yield event.plain_result("ℹ️ 还没有生成分项目录图。")
                return
            if keyword.startswith("加入收藏"):
                text, image = await self._fav_add(event, keyword[4:].strip())
                yield self._image_text_result(event, image, text)
                return
            if keyword in {"全部加入收藏", "全部加入", "收藏全部", "全部收藏"}:
                text, image = await self._fav_add_all(event)
                yield self._image_text_result(event, image, text)
                return
            if keyword.startswith(("收藏选择", "选择收藏")):
                text, image = await self._fav_pick(event, keyword[4:].strip())
                yield self._image_text_result(event, image, text)
                return
            if keyword in {"刷新", "换一家", "再换"}:
                text, image = await self._grilen_refresh(event)
                yield self._image_text_result(event, image, text)
                return
            if keyword == "收藏列表":
                text, image = await self._fav_list(event)
                yield self._image_text_result(event, image, text)
                return
            if keyword.startswith("移除收藏"):
                yield event.plain_result(await self._fav_remove(event, keyword[4:].strip()))
                return
            if keyword.startswith("分项"):
                type_name = keyword[2:].strip()
                if not type_name:
                    yield event.plain_result("用法：/pl 格连 分项 分项名，比如 /pl 格连 分项 单人椅")
                    return
                text, image = await self._grilen_type(type_name, event)
                yield self._image_text_result(event, image, text)
                return
            text, image = await self._grilen_search(event, keyword)
            yield self._image_text_result(event, image, text)
            return

        if action in {"星订单播报", "星订单"}:
            yield event.plain_result(await self._star_order_switch(event, argument))
            return

        if action in {"抽奖播报测试", "播报测试"}:
            yield event.plain_result(await self._lottery_push_test(event))
            return

        if action in {"抽奖报名统计", "报名统计"}:
            result = await self._lottery_stats(event, argument)
            if isinstance(result, list):
                yield event.chain_result(result)
            else:
                yield event.plain_result(result)
            return

        if action == "自动签到":
            yield event.plain_result(await self._auto_sign(event, argument))
            return

        if action == "签到":
            yield event.plain_result(await self._manual_sign(event))
            return

        if action in {"状态", "status", "info"}:
            yield event.plain_result(await self._status_text())
            return

        if action == "友邻":
            yield event.plain_result(self._neighbor_text(argument))
            return

        if action.casefold() in {"每日", "daily"}:
            yield event.plain_result(await self._daily_switch(event, argument))
            return

        if action == "news":
            async for result in self._news(event, argument):
                yield result
            return

        key = IMAGE_ALIASES.get(action)
        if key:
            if key == "鲜花杂交":
                if argument:
                    chart = self._flower_chart_path(argument)
                    if chart:
                        yield event.image_result(chart)
                        return
                    yield event.plain_result(
                        f"没找到「{argument}」的杂交图，发 /pl 杂交 看看有哪些花吧。"
                    )
                    return
                overview = self._flower_chart_overview()
                if overview:
                    yield event.image_result(overview)
                else:
                    yield event.plain_result(self._flower_chart_list())
                return
            if key == "星海":
                paths = self._image_paths(key)
                if not paths:
                    yield event.plain_result("ℹ️ 还没有配置「星海」的图片。")
                    return
                for path in paths:
                    yield event.image_result(path)
                return
            if key == "焕彩果王":
                paths = self._image_paths(key)
                if not paths:
                    yield event.plain_result("ℹ️ 还没有配置「焕彩果王」的图片。")
                    return
                yield event.chain_result(
                    [Image.fromFileSystem(path) for path in paths],
                )
                return
            image_path = self._image_path(key)
            if not image_path:
                yield event.plain_result(f"ℹ️ 还没有配置「{key}」的图片。")
            else:
                yield event.image_result(str(image_path))
            return

        yield event.plain_result("没认出这个指令，发 /pl help 看看菜单吧。")

    # ------------------------------------------------------------ 绑定

    async def _bind(self, event: AstrMessageEvent):
        if not event.get_group_id():
            yield event.plain_result("这个功能只在群里用哦。")
            return
        qq = event.get_sender_id()
        bindings = await self._bindings()
        if len(bindings.get(qq) or []) >= MAX_ACCOUNTS:
            yield event.plain_result(f"最多只能绑定 {MAX_ACCOUNTS} 个账号，先删一个吧。")
            return

        yield event.plain_result("正在生成米游社二维码，请稍等…")
        try:
            async with httpx.AsyncClient(timeout=30.0, follow_redirects=True) as client:
                url, ticket = await self.api.create_qr(client)
                png = self._qr_png(url)
                path = self._temp_png(png, f"qr-{qq}-{int(time.time())}")
                chain = MessageChain()
                chain.chain.append(At(qq=qq))
                chain.chain.append(Plain(f" 请在 60 秒内用米游社 App 扫码，仅限 @{qq} 本人。"))
                chain.chain.append(Image.fromFileSystem(str(path)))
                sent = await self._send_with_id(event, chain)
                asyncio.create_task(self._recall_later(event, sent, 60))

                info = await self.api.wait_qr(client, ticket, wait_seconds=60)
        except TimeoutError:
            yield event.plain_result("二维码已过期，重新发 /pl 扫码绑定 吧。")
            return
        except Exception:
            logger.warning("扫码绑定失败", exc_info=True)
            yield event.plain_result("生成二维码失败，看下插件日志。")
            return

        rows = bindings.setdefault(qq, [])
        for row in rows:
            if str(row.get("stuid")) == info["stuid"]:
                row.update(
                    {
                        "stoken": info["stoken"],
                        "mid": info["mid"],
                        "added_at": datetime.now(CHINA_TZ).isoformat(timespec="seconds"),
                    },
                )
                await self._save_bindings(bindings)
                asyncio.create_task(self._recall_later(event, sent, 0))
                yield event.plain_result("这个账号已经绑定过，已刷新登录状态。")
                return
        rows.append(
            {
                "stuid": info["stuid"],
                "stoken": info["stoken"],
                "mid": info["mid"],
                "name": f"米游社账号{len(rows) + 1}",
                "added_at": datetime.now(CHINA_TZ).isoformat(timespec="seconds"),
            },
        )
        await self._save_bindings(bindings)
        asyncio.create_task(self._recall_later(event, sent, 0))
        if event.get_group_id():
            groups = await self.signin.groups()
            if event.unified_msg_origin not in groups:
                groups.append(event.unified_msg_origin)
                await self.signin.set_groups(groups)
        yield event.plain_result(
            f"✅ 绑定成功，当前已绑定 {len(rows)} 个账号。\n"
            "每日 00:10 会自动签到（需要管理员先开 /pl 自动签到 on）。",
        )

    @staticmethod
    def _qr_png(text: str) -> bytes:
        image = qrcode.make(text)
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        return buffer.getvalue()

    def _temp_png(self, content: bytes, name: str) -> Path:
        directory = self.data_dir / "generated" / "qrcode"
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"{name}.png"
        path.write_bytes(content)
        return path

    async def _send_with_id(self, event: AstrMessageEvent, chain: MessageChain) -> Any:
        """优先用 OneBot 的 send_group_msg 发送，才能拿到 message_id 撤回。"""

        group_id = event.get_group_id()
        bot_api = getattr(getattr(event, "bot", None), "api", None)
        if group_id and bot_api is not None:
            segments: list[dict[str, Any]] = []
            for comp in chain.chain:
                if isinstance(comp, Plain):
                    segments.append({"type": "text", "data": {"text": comp.text}})
                elif isinstance(comp, At):
                    segments.append({"type": "at", "data": {"qq": str(comp.qq)}})
                elif isinstance(comp, Image):
                    path = getattr(comp, "file", "") or getattr(comp, "url", "")
                    segments.append({"type": "image", "data": {"file": str(path)}})
            try:
                return await bot_api.call_action(
                    "send_group_msg",
                    group_id=int(group_id),
                    message=segments,
                )
            except Exception:
                logger.warning("send_group_msg 发送失败，退回普通发送", exc_info=True)
        return await event.send(chain)

    async def _recall_later(
        self,
        event: AstrMessageEvent,
        sent: Any,
        delay: int,
    ) -> None:
        await asyncio.sleep(delay)
        message_id = None
        if isinstance(sent, dict):
            message_id = sent.get("message_id") or (sent.get("data") or {}).get("message_id")
        else:
            message_id = getattr(sent, "message_id", None) or getattr(sent, "id", None)
            if message_id is None:
                message_obj = getattr(sent, "message_obj", None)
                message_id = getattr(message_obj, "message_id", None)
        if not message_id:
            logger.warning("二维码撤回跳过：没有拿到 message_id")
            return
        try:
            bot_api = getattr(getattr(event, "bot", None), "api", None)
            if bot_api is None:
                logger.warning("二维码撤回跳过：当前平台没有 bot.api")
                return
            await bot_api.call_action("delete_msg", message_id=message_id)
        except Exception:
            logger.warning("二维码撤回失败", exc_info=True)

    async def _list(self, event: AstrMessageEvent) -> str:
        qq = event.get_sender_id()
        bindings = await self._bindings()
        # 顺手把去重后的结果写回，清掉历史遗留的重复账号。
        await self._save_bindings(bindings)
        rows = bindings.get(qq) or []
        if not rows:
            return "还没有绑定账号，发 /pl 扫码绑定 试试。"
        lines = [f"📋 已绑定 {len(rows)} 个米游社账号"]
        for index, row in enumerate(rows, start=1):
            uid = str(row.get("stuid") or "")
            masked = uid[:3] + "****" + uid[-2:] if len(uid) > 6 else uid
            lines.append(f"{index}. {row.get('name') or '米游社账号'}（UID {masked}）")
        return "\n".join(lines)

    async def _remove(self, event: AstrMessageEvent, argument: str) -> str:
        qq = event.get_sender_id()
        bindings = await self._bindings()
        rows = bindings.get(qq) or []
        if not rows:
            return "还没有绑定账号。"
        if not argument.isdigit():
            return "用法：/pl 删除账号 <序号>，先看 /pl 绑定列表。"
        index = int(argument) - 1
        if index < 0 or index >= len(rows):
            return f"没有第 {argument} 个账号。"
        removed = rows.pop(index)
        await self._save_bindings(bindings)
        return f"✅ 已解除绑定：{removed.get('name') or '米游社账号'}。"

    # ------------------------------------------------------------ 星空街市抽奖

    @staticmethod
    def _lottery_gid(event: AstrMessageEvent) -> str:
        return str(event.get_group_id() or "")

    @staticmethod
    def _sender_name(event: AstrMessageEvent) -> str:
        return str(event.get_sender_name() or event.get_sender_id())

    async def _lottery_join(self, event: AstrMessageEvent) -> str:
        gid = self._lottery_gid(event)
        if not gid:
            return "❌ 抽奖报名只能在群里用哦。"
        result = await self.lottery.join(
            gid,
            str(event.get_sender_id()),
            self._sender_name(event),
        )
        await self.lottery.set_umo(gid, event.unified_msg_origin)
        if result.get("duplicate"):
            return f"🪐 你已经在名单里啦，是 {result['number']} 号~"
        return (
            "🪐 星空街市抽奖 · 报名成功！"
            f"你是 {result['number']} 号，今天一共 {result['total']} 个人~"
        )

    async def _lottery_leave(self, event: AstrMessageEvent) -> str:
        gid = self._lottery_gid(event)
        if not gid:
            return "❌ 这个指令只能在群里用哦。"
        if await self.lottery.leave(gid, str(event.get_sender_id())):
            return "🪐 已帮你退出今天的抽奖，明天再来玩咯！"
        return "🪐 你今天还没报名呢，要不要先发 /pl 抽奖报名？"

    async def _lottery_auto(self, event: AstrMessageEvent, enabled: bool) -> str:
        gid = self._lottery_gid(event)
        if not gid:
            return "❌ 这个指令只能在群里用哦。"
        qq = str(event.get_sender_id())
        if enabled:
            added = await self.lottery.auto_on(gid, qq, self._sender_name(event))
            if added:
                return "🪐 已开启自动报名，之后的每一天都会自动帮你占个位置~"
            return "🪐 你已经在自动报名名单里啦，每天都会自动参加~"
        if await self.lottery.auto_off(gid, qq):
            return "🪐 已关闭自动报名，之后需要自己发 /pl 抽奖报名。"
        return "🪐 你本来就没开自动报名呢~"

    async def _test_command(self, event: AstrMessageEvent, argument: str):
        if not event.is_admin():
            return "❌ 测试指令仅管理员可用。"
        arg = argument.strip()
        lowered = arg.casefold()
        if not lowered.startswith("at"):
            return "用法：/pl test at <QQ号>"
        qq = arg[2:].strip()
        if not qq.isdigit():
            return "用法：/pl test at <QQ号>"
        try:
            component = At(qq=qq, name=qq)
        except TypeError:
            component = At(qq=qq)
        return [Plain("测试 @："), component, Plain(" 收到请回我一声~")]

    async def _cards_for_names(self, names: list[str], limit: int = 20) -> list[dict[str, Any]]:
        cards: list[dict[str, Any]] = []
        try:
            await self.xbgd.ensure_catalog()
        except Exception:
            logger.warning("图鉴缓存不可用，缩略图跳过", exc_info=True)
            return cards
        async with httpx.AsyncClient(timeout=20.0, follow_redirects=True) as client:
            for index, name in enumerate(names[:limit], start=1):
                item = self.xbgd.find_by_name(name)
                thumb = None
                if item:
                    try:
                        thumb = await self.xbgd.ensure_thumb(item, client)
                    except Exception:
                        logger.debug("缩略图获取失败：%s", item.get("name"), exc_info=True)
                cards.append({"no": index, "name": name, "thumb": thumb})
        return cards

    async def _thumb_cards(self, items: list[dict[str, Any]], limit: int = 20) -> list[dict[str, Any]]:
        cards: list[dict[str, Any]] = []
        try:
            await self.xbgd.ensure_catalog()
        except Exception:
            logger.warning("图鉴缓存不可用，缩略图跳过", exc_info=True)
            return cards
        async with httpx.AsyncClient(timeout=20.0, follow_redirects=True) as client:
            for index, item in enumerate(items[:limit], start=1):
                thumb = None
                try:
                    thumb = await self.xbgd.ensure_thumb(item, client)
                except Exception:
                    logger.debug("缩略图获取失败：%s", item.get("name"), exc_info=True)
                cards.append({"no": index, "name": str(item.get("name") or ""), "thumb": thumb})
        return cards

    @staticmethod
    def _image_text_result(event: AstrMessageEvent, image: Any, text: str) -> Any:
        parts = []
        if text:
            parts.append(Plain(text + ("\n" if image else "")))
        if image:
            parts.append(Image.fromFileSystem(str(image)))
        return event.chain_result(parts)

    async def _grilen_type(self, type_name: str, event: AstrMessageEvent | None = None) -> tuple[str, Any]:
        result = await self.grilen_shop.list_by_type(type_name, limit=10)
        if not result.get("ok"):
            return f"❌ 搜索失败：{result.get('error') or '未知错误'}", None
        rows = result.get("rows") or []
        if not rows:
            return f"🔍 没找到「{type_name}」分项的商品，检查下分项名？发 /pl 格连 目录 看全部。", None
        if event is not None:
            await self._save_refresh(event, "type", type_name, [row["code"] for row in rows])
        lines = [f"🏷️ 格连商店「{type_name}」最近 {len(rows)} 件"]
        for index, row in enumerate(rows, start=1):
            bits = [row["name"]]
            if row.get("count"):
                bits.append(f"×{row['count']}")
            if row.get("price"):
                bits.append(f"{row['price']} 碎钱")
            tail = f"星空码 {row['code']}"
            if row.get("author"):
                tail += f" · {row['author']}"
            lines.append(f"{index}. " + " ".join(bits) + f"\n   {tail}")
        names = [row["name"] for row in rows]
        cards = await self._cards_for_names(names)
        image = self.cards.render(f"格连商店 · {type_name}", cards) if cards else None
        return "\n".join(lines), image

    async def _grilen_search(self, event: AstrMessageEvent, argument: str) -> tuple[str, Any]:
        keyword = argument.strip()
        if not keyword:
            return (
                "🔍 格连商店搜索\n"
                "用法：/pl 格连商店 道具名\n"
                "例：/pl 格连商店 茄子种子"
            ), None
        result = await self.grilen_shop.search(keyword, limit=5)
        if not result.get("ok"):
            return f"❌ 搜索失败：{result.get('error') or '未知错误'}", None
        rows = result.get("rows") or []
        if not rows:
            return f"🔍 格连商店里没找到「{keyword}」。", None
        lines = [f"🔍 格连商店「{keyword}」（共 {result.get('total') or 0} 条，显示前 {len(rows)} 条）"]
        for index, row in enumerate(rows, start=1):
            bits = [row["name"]]
            if row.get("count"):
                bits.append(f"×{row['count']}")
            if row.get("price"):
                bits.append(f"{row['price']} 碎钱")
            tail = f"星空码 {row['code']}"
            if row.get("author"):
                tail += f" · {row['author']}"
            lines.append(f"{index}. " + " ".join(bits) + f"\n   {tail}")
        names = [row["name"] for row in rows]
        cards = await self._cards_for_names(names)
        image = self.cards.render(f"格连商店 · {keyword}", cards) if cards else None
        await self._save_refresh(event, "search", keyword, [row["code"] for row in rows])
        return "\n".join(lines), image

    async def _save_refresh(self, event: AstrMessageEvent, mode: str, keyword: str, codes: list[str]) -> None:
        try:
            scope = f"{event.get_group_id() or ''}:{event.get_sender_id()}"
            data = await self.get_kv_data("grilen_refresh", {})
            data = data if isinstance(data, dict) else {}
            data[scope] = {"mode": mode, "keyword": keyword, "codes": [c for c in codes if c]}
            await self.put_kv_data("grilen_refresh", data)
        except Exception:
            logger.debug("刷新状态保存失败", exc_info=True)

    async def _grilen_refresh(self, event: AstrMessageEvent) -> tuple[str, Any]:
        scope = f"{event.get_group_id() or ''}:{event.get_sender_id()}"
        data = await self.get_kv_data("grilen_refresh", {})
        state = data.get(scope) if isinstance(data, dict) else None
        if not state or not state.get("keyword"):
            return "❌ 还没有可以刷新的搜索，先发 /pl 格连 关键词 或 /pl 格连 分项 名称。", None
        mode = str(state.get("mode") or "search")
        keyword = str(state.get("keyword") or "")
        excluded = {str(c) for c in state.get("codes") or [] if str(c)}
        if mode == "type":
            result = await self.grilen_shop.list_by_type(keyword, limit=10, exclude_codes=excluded)
        else:
            result = await self.grilen_shop.search(keyword, limit=5, exclude_codes=excluded)
        if not result.get("ok"):
            return f"❌ 搜索失败：{result.get('error') or '未知错误'}", None
        rows = result.get("rows") or []
        if not rows:
            return f"❌ 「{keyword}」的星空码已经全部展示过了，没有别的可换。", None
        merged = list(excluded) + [row["code"] for row in rows if row.get("code")]
        data[scope] = {"mode": mode, "keyword": keyword, "codes": merged}
        await self.put_kv_data("grilen_refresh", data)
        lines = [f"🔄 已刷新「{keyword}」（跳过 {len(excluded)} 个旧星空码）"]
        for index, row in enumerate(rows, start=1):
            bits = [row["name"]]
            if row.get("count"):
                bits.append(f"×{row['count']}")
            if row.get("price"):
                bits.append(f"{row['price']} 碎钱")
            tail = f"星空码 {row['code']}"
            if row.get("author"):
                tail += f" · {row['author']}"
            lines.append(f"{index}. " + " ".join(bits) + f"\n   {tail}")
        names = [row["name"] for row in rows]
        cards = await self._cards_for_names(names)
        image = self.cards.render(f"格连商店 · {keyword}", cards) if cards else None
        return "\n".join(lines), image

    @staticmethod
    def _fav_scope(event: AstrMessageEvent) -> str:
        return f"{event.get_group_id() or ''}:{event.get_sender_id()}"

    async def _fav_for(self, scope: str) -> list[dict[str, Any]]:
        data = await self.get_kv_data("grilen_favorites", {})
        if not isinstance(data, dict):
            return []
        rows = data.get(scope) or []
        return rows if isinstance(rows, list) else []

    async def _fav_save(self, scope: str, rows: list[dict[str, Any]]) -> None:
        data = await self.get_kv_data("grilen_favorites", {})
        data = data if isinstance(data, dict) else {}
        data[scope] = rows
        await self.put_kv_data("grilen_favorites", data)

    async def _fav_add(self, event: AstrMessageEvent, keyword: str) -> tuple[str, Any]:
        if not event.get_group_id():
            return "❌ 收藏只能在群里用哦。", None
        if not keyword:
            return "用法：/pl 格连 加入收藏 物品名或关键词", None
        try:
            await self.xbgd.ensure_catalog()
        except Exception:
            logger.warning("图鉴数据拉取失败", exc_info=True)
            return "❌ 图鉴数据还没准备好，先让管理员发 /pl 图鉴 更新。", None
        matches = self.xbgd.search(keyword, limit=10)
        if not matches:
            return f"🔍 图鉴里没找到「{keyword}」，换个关键词试试。", None
        if len(matches) == 1:
            item = matches[0]
            scope = self._fav_scope(event)
            rows = await self._fav_for(scope)
            if any(str(r.get("id")) == str(item.get("id")) for r in rows):
                return f"⭐ 「{item.get('name')}」已经在你的收藏里了。", None
            if len(rows) >= 10:
                return "⭐ 收藏已经满 10 件了，先用 /pl 格连 移除收藏 清掉几件吧。", None
            rows.append({"id": str(item.get("id")), "name": str(item.get("name"))})
            await self._fav_save(scope, rows)
            cards = await self._thumb_cards([item])
            image = self.cards.render("已加入收藏", cards) if cards else None
            return f"⭐ 已收藏「{item.get('name')}」，当前收藏 {len(rows)} 件。", image
        pending = await self.get_kv_data("grilen_pending", {})
        pending = pending if isinstance(pending, dict) else {}
        pending[self._fav_scope(event)] = [str(it.get("id")) for it in matches]
        await self.put_kv_data("grilen_pending", pending)
        lines = [f"🔍 图鉴里找到 {len(matches)} 个「{keyword}」："]
        for index, item in enumerate(matches, start=1):
            lines.append(f"{index}. {item.get('name')}（{self.xbgd.category_label(str(item.get('categoryCode')))}）")
        lines.append("发 /pl 格连 收藏选择 <编号> 来选一个。")
        cards = await self._thumb_cards(matches)
        image = self.cards.render(f"选择收藏 · {keyword}", cards) if cards else None
        return "\n".join(lines), image

    async def _fav_add_all(self, event: AstrMessageEvent) -> tuple[str, Any]:
        if not event.get_group_id():
            return "❌ 收藏只能在群里用哦。", None
        scope = self._fav_scope(event)
        pending = await self.get_kv_data("grilen_pending", {})
        ids = (pending.get(scope) if isinstance(pending, dict) else None) or []
        if not ids:
            return "❌ 没有可加入的候选，先发 /pl 格连 加入收藏 关键词。", None
        rows = await self._fav_for(scope)
        added = skipped = full = 0
        items = []
        for item_id in ids:
            item = self.xbgd.item_by_id(item_id)
            if not item:
                continue
            if any(str(r.get("id")) == str(item.get("id")) for r in rows):
                skipped += 1
                continue
            if len(rows) >= 10:
                full += 1
                continue
            rows.append({"id": str(item.get("id")), "name": str(item.get("name"))})
            items.append(item)
            added += 1
        await self._fav_save(scope, rows)
        if isinstance(pending, dict):
            pending.pop(scope, None)
            await self.put_kv_data("grilen_pending", pending)
        cards = await self._thumb_cards(items, limit=10)
        image = self.cards.render("已加入收藏", cards) if cards else None
        return (
            f"⭐ 已加入收藏 {added} 件"
            + (f"，跳过重复 {skipped} 件" if skipped else "")
            + (f"，超出上限未加 {full} 件" if full else "")
            + f"，当前收藏 {len(rows)} 件。",
            image,
        )

    async def _fav_pick(self, event: AstrMessageEvent, arg: str) -> tuple[str, Any]:
        if not arg.strip().isdigit():
            return "用法：/pl 格连 收藏选择 <编号>", None
        index = int(arg.strip())
        scope = self._fav_scope(event)
        pending = await self.get_kv_data("grilen_pending", {})
        ids = (pending.get(scope) if isinstance(pending, dict) else None) or []
        if not 1 <= index <= len(ids):
            return "❌ 编号不在候选列表里，重新发一次 /pl 格连 加入收藏 关键词。", None
        item = self.xbgd.item_by_id(ids[index - 1])
        if not item:
            return "❌ 找不到这个物品，可能图鉴更新了，重新搜一次吧。", None
        rows = await self._fav_for(scope)
        if not any(str(r.get("id")) == str(item.get("id")) for r in rows):
            if len(rows) >= 10:
                return "⭐ 收藏已经满 10 件了，先用 /pl 格连 移除收藏 清掉几件吧。", None
            rows.append({"id": str(item.get("id")), "name": str(item.get("name"))})
            await self._fav_save(scope, rows)
        pending.pop(scope, None)
        await self.put_kv_data("grilen_pending", pending)
        cards = await self._thumb_cards([item])
        image = self.cards.render("已加入收藏", cards) if cards else None
        return f"⭐ 已收藏「{item.get('name')}」，当前收藏 {len(rows)} 件。", image

    async def _fav_list(self, event: AstrMessageEvent) -> tuple[str, Any]:
        if not event.get_group_id():
            return "❌ 收藏只能在群里用哦。", None
        rows = await self._fav_for(self._fav_scope(event))
        if not rows:
            return "⭐ 你还没有收藏，发 /pl 格连 加入收藏 关键词 试试。", None
        lines = [f"⭐ 我的收藏（共 {len(rows)} 件，自动查询格连商店在售）"]
        items = []
        for index, row in enumerate(rows, start=1):
            name = str(row.get("name") or "")
            item = self.xbgd.item_by_id(row.get("id"))
            label = ""
            if item:
                cat = self.xbgd.category_label(str(item.get("categoryCode") or ""))
                sub = str(item.get("subcategoryCode") or "")
                label = f"（{cat}）" if cat else ""
                items.append({"id": row.get("id"), "name": name, "imageUrl": item.get("imageUrl")})
            lines.append(f"{index}. {name}{label}")
            try:
                result = await self.grilen_shop.search(name, limit=3)
                sale_rows = (result.get("rows") or []) if result.get("ok") else []
            except Exception:
                sale_rows = []
            if not sale_rows:
                lines.append("   暂无在售")
                continue
            for sale in sale_rows:
                bits = [sale["name"]]
                if sale.get("count"):
                    bits.append(f"×{sale['count']}")
                if sale.get("price"):
                    bits.append(f"{sale['price']} 碎钱")
                tail = f"星空码 {sale.get('code')}"
                if sale.get("author"):
                    tail += f" · {sale['author']}"
                lines.append("   " + " ".join(bits) + f"｜{tail}")
        if len(rows) >= 10:
            lines.append("（收藏已满 10 件，新增前先移除几件）")
        cards = await self._thumb_cards(items, limit=10)
        for index, card in enumerate(cards, start=1):
            card["no"] = index
        image = self.cards.render("我的收藏", cards, rows=2) if cards else None
        return "\n".join(lines), image

    async def _fav_remove(self, event: AstrMessageEvent, arg: str) -> str:
        if not event.get_group_id():
            return "❌ 收藏只能在群里用哦。"
        scope = self._fav_scope(event)
        rows = await self._fav_for(scope)
        if not rows:
            return "⭐ 你还没有收藏呢。"
        arg = arg.strip()
        if not arg:
            return "用法：/pl 格连 移除收藏 <编号或名字>"
        if arg.isdigit():
            index = int(arg)
            if not 1 <= index <= len(rows):
                return f"❌ 编号超出范围，你当前有 {len(rows)} 件收藏。"
            removed = rows.pop(index - 1)
        else:
            matches = [r for r in rows if arg.casefold() in str(r.get("name") or "").casefold()]
            if not matches:
                return f"🔍 收藏里没有「{arg}」。"
            removed = matches[0]
            rows.remove(removed)
        await self._fav_save(scope, rows)
        return f"🗑️ 已移除「{removed.get('name')}」，还剩 {len(rows)} 件收藏。"

    async def _catalog_admin(self, sub: str) -> str:
        sub = sub.strip()
        if sub in {"更新", "更新图鉴", "同步"}:
            try:
                catalog, changed = await self.xbgd.ensure_catalog(force=True)
            except Exception as exc:
                logger.warning("图鉴更新失败：%s", exc, exc_info=True)
                return f"❌ 图鉴更新失败：{exc}"
            if changed:
                return (
                    f"✅ 图鉴已更新：版本 {catalog.get('revision')}，共 {len(catalog.get('items') or [])} 条。"
                )
            return f"ℹ️ 图鉴已是最新：版本 {catalog.get('revision')}。"
        if sub in {"预下载", "预下载缩略图"}:
            try:
                await self.xbgd.ensure_catalog()
            except Exception as exc:
                return f"❌ 图鉴还没缓存，先发 /pl 图鉴 更新（{exc}）。"
            stats = await self.xbgd.preload_thumbs()
            return (
                f"✅ 缩略图预下载完成：共 {stats['total']} 张，"
                f"新增 {stats['done']}、跳过 {stats['skipped']}、失败 {stats['failed']}。"
            )
        return "用法：/pl 图鉴 更新　/pl 图鉴 预下载（仅管理员）"

    async def _star_order_switch(self, event: AstrMessageEvent, argument: str) -> str:
        gid = self._lottery_gid(event)
        if not gid:
            return "❌ 这个指令只能在群里用哦。"
        if not event.is_admin():
            return "❌ 星订单播报开关仅允许群管理员操作。"
        action = argument.strip().casefold()
        if action in {"on", "开", "开启"}:
            await self.star_order.set_on(gid, True)
            await self.star_order.set_umo(gid, event.unified_msg_origin)
            return "✅ 已开启星订单整点播报（02:00~06:00 静默）。"
        if action in {"off", "关", "关闭"}:
            await self.star_order.set_on(gid, False)
            return "✅ 已关闭星订单整点播报。"
        state = await self.star_order.is_on(gid)
        return "🛰️ 星订单播报：开启中" if state else "🛰️ 星订单播报：已关闭"

    async def _lottery_push_test(self, event: AstrMessageEvent) -> str:
        if not event.is_admin():
            return "❌ 播报测试仅管理员可用。"
        gid = self._lottery_gid(event)
        if not gid:
            return "❌ 这个指令只能在群里用哦。"
        ok = await self.lottery.push_test(gid, str(event.get_sender_id()))
        return "✅ 已发送测试（只 @ 你一个人），看看有没有被提醒。" if ok else "❌ 测试发送失败，稍后看日志。"

    async def _lottery_stats(self, event: AstrMessageEvent, argument: str):
        gid = self._lottery_gid(event)
        if not gid:
            return "❌ 这个指令只能在群里用哦。"
        if not event.is_admin():
            return "❌ 报名统计开关仅允许群管理员操作。"
        action = argument.strip().casefold()
        if action in {"on", "开", "开启"}:
            await self.lottery.set_stats(gid, True)
            await self.lottery.set_umo(gid, event.unified_msg_origin)
            return "✅ 已开启本群的抽奖播报，每天 21:00 发预组名单、21:08 发截止提醒。"
        if action in {"off", "关", "关闭"}:
            await self.lottery.set_stats(gid, False)
            return "✅ 已关闭本群的抽奖播报。"
        state = await self.lottery._state(gid)
        head = "🪐 抽奖播报：开启中" if state.get("on") else "🪐 抽奖播报：已关闭"
        parts = [Plain(head + "\n")]
        parts.extend(self.lottery.build_status_message(state.get("entries") or []))
        return parts

    # ------------------------------------------------------------ 活动签到

    async def _bind_activity(self, event: AstrMessageEvent, argument: str) -> str:
        cookie = argument.strip()
        if not cookie:
            return "用法：/pl 活动绑定 <米游社网页 Cookie>（含 ltuid_v2、cookie_token_v2）"
        if len(cookie) < 30:
            return "Cookie 看起来不完整，请把整行复制过来。"
        ltuid = Miyoushe.cookie_value(
            cookie,
            "ltuid_v2",
            "ltuid",
            "account_id_v2",
            "account_id",
        )
        if not ltuid:
            return "Cookie 里没找到 ltuid/account_id，请重新复制。"
        await self.activity.set_cookie(str(event.get_sender_id()), cookie)
        cookie_check = f"✅ 已记录活动签到 Cookie（米游社 UID {ltuid}）。"
        try:
            async with httpx.AsyncClient(timeout=20.0, follow_redirects=True) as client:
                roles = await self.api.game_roles(client, cookie)
            if roles:
                role = roles[0]
                cookie_check += (
                    f"\n识别到角色：{role.get('nickname')}（{role.get('game_uid')}）"
                    f" · {role.get('region_name') or role.get('region')}"
                )
            else:
                cookie_check += "\n⚠️ 这个 Cookie 下没有查到星布谷地角色，签到会用不了。"
        except Exception:
            logger.debug("绑定后角色校验失败", exc_info=True)
        try:
            bot_api = getattr(getattr(event, "bot", None), "api", None)
            message_id = getattr(getattr(event, "message_obj", None), "message_id", None)
            if bot_api is not None and message_id:
                await bot_api.call_action("delete_msg", message_id=message_id)
        except Exception:
            logger.debug("撤回活动绑定消息失败", exc_info=True)
        return cookie_check + "\n如消息还在群里，请手动撤回。"

    async def _unbind_activity(self, event: AstrMessageEvent) -> str:
        if await self.activity.clear_cookie(str(event.get_sender_id())):
            return "✅ 已清除活动签到 Cookie。"
        return "你还没绑定活动签到 Cookie 呢。"

    # ------------------------------------------------------------ 格连市场

    @staticmethod
    def _split_keyword_code(argument: str) -> tuple[str, str]:
        parts = argument.strip().rsplit(maxsplit=1)
        if len(parts) < 2:
            return "", ""
        return parts[0].strip(), parts[1].strip()

    async def _market_register(self, event: AstrMessageEvent, argument: str) -> str:
        text = argument.strip()
        if not text:
            return "用法：/pl 市场登记 <关键词> [星空码]，不填星空码就用你自己绑定的那个。"
        keyword, code = text, ""
        parts = text.rsplit(maxsplit=1)
        if len(parts) == 2 and CODE_PATTERN.match(parts[1].strip().upper()):
            keyword, code = parts[0].strip(), parts[1].strip().upper()
        if not code:
            bind = await self.market.bind_of(str(event.get_sender_id()))
            code = str(bind.get("code") or "").upper()
            if not code:
                return "你还没绑定星空码，先发 /pl 绑定 <星空码>，或者直接在指令后面写上星空码。"
        if not keyword:
            return "用法：/pl 市场登记 <关键词> [星空码]"
        if not CODE_PATTERN.match(code):
            return "星空码要是 8 位字母数字混合，比如 8YBP3CUM。"
        result = await self.market.register(keyword, code)
        if result == "dup":
            return f"💰「{keyword}」里已经有 {code} 啦，不用重复登记~"
        if result == "full":
            return f"💰「{keyword}」已经满 3 个星空码了，等有人反馈失效再来吧~"
        return f"💰 已登记：{keyword} → {code}"

    async def _market_query(self, argument: str) -> str:
        keyword = argument.strip()
        if not keyword:
            return "用法：/pl 市场查询 <关键词>"
        codes = await self.market.query(keyword)
        if not codes:
            return f"💰「{keyword}」还没有人登记呢。"
        lines = [f"💰格连市场 · {keyword}💰"]
        for index, code in enumerate(codes, start=1):
            lines.append(f"{index}. {code}")
        return "\n".join(lines)

    async def _market_feedback(self, argument: str) -> str:
        keyword, code = self._split_keyword_code(argument)
        if not keyword or not code:
            return "用法：/pl 市场反馈 <关键词> <星空码>"
        if await self.market.feedback(keyword, code.upper()):
            return f"💰 已把 {code.upper()} 从「{keyword}」里移除，谢谢反馈~"
        return f"💰「{keyword}」里没找到 {code.upper()}。"

    async def _market_list(self) -> str:
        items = await self.market.list_items()
        if not items:
            return "💰格连市场还是空的，发 /pl 市场登记 开始登记吧~"
        lines = ["💰格连市场💰"]
        for keyword in sorted(items):
            codes = "".join(f"【{code}】" for code in items[keyword])
            lines.append(f"· {keyword}{codes}")
        return "\n".join(lines)

    async def _market_remove(self, event: AstrMessageEvent, argument: str) -> str:
        keyword = argument.strip()
        if not keyword:
            return "用法：/pl 市场下架 <关键词>（管理员）"
        if not event.is_admin():
            return "❌ 下架分项仅允许管理员操作。"
        if await self.market.remove(keyword):
            return f"💰 已下架「{keyword}」。"
        return f"💰 没有「{keyword}」这个分项。"

    async def _market_bind(self, event: AstrMessageEvent, argument: str) -> str:
        value = argument.strip()
        if not value:
            return "用法：/pl 绑定 <UID 或 星空码>"
        result = await self.market.bind(str(event.get_sender_id()), value)
        if result.startswith("ok:"):
            field = result.split(":", 1)[1]
            label = "UID" if field == "uid" else "星空码"
            return f"💰 已绑定{label}：{value.strip()}"
        return result

    async def _market_unbind(self, event: AstrMessageEvent, argument: str) -> str:
        kind = argument.strip().lower()
        if kind in {"uid", "星空码", "码", "code"}:
            kind = "uid" if kind == "uid" else "code"
        else:
            kind = ""
        removed = await self.market.unbind(str(event.get_sender_id()), kind)
        if not removed:
            return "💰 你还没绑定过东西呢。"
        labels = [name for name, ok in removed.items() if ok]
        text = "、".join("UID" if name == "uid" else "星空码" for name in labels)
        return f"💰 已解绑：{text}"

    @staticmethod
    def _event_image_sources(event: AstrMessageEvent) -> list[str]:
        message = getattr(getattr(event, "message_obj", None), "message", None) or []
        sources: list[str] = []
        for component in message:
            if not isinstance(component, Image):
                continue
            value = (
                getattr(component, "file", "")
                or getattr(component, "path", "")
                or getattr(component, "url", "")
            )
            if value:
                sources.append(str(value))
        return sources[:4]

    async def _download_event_images(
        self,
        sources: list[str],
        folder: Path,
    ) -> list[Path]:
        await asyncio.to_thread(folder.mkdir, parents=True, exist_ok=True)
        paths: list[Path] = []
        async with httpx.AsyncClient(timeout=30.0, follow_redirects=True) as client:
            for index, source in enumerate(sources):
                target = folder / f"{index}.png"
                if source.startswith(("http://", "https://")):
                    response = await client.get(source)
                    response.raise_for_status()
                    await asyncio.to_thread(target.write_bytes, response.content)
                else:
                    data = await asyncio.to_thread(Path(source).read_bytes)
                    await asyncio.to_thread(target.write_bytes, data)
                paths.append(target)
        return paths

    async def _daily_market_add(self, event: AstrMessageEvent, argument: str) -> str:
        content = argument.strip().strip("【】").strip()
        qq = str(event.get_sender_id())
        bind = await self.market.bind_of(qq)
        if not bind.get("code"):
            return "还没绑定星空码，先发 /pl 绑定 <星空码>。"
        sources = self._event_image_sources(event)
        if not sources:
            return "把 1～4 张截图和指令一起发过来，例如：/pl 每日市场登记 【今日市集】（附图）"
        today = datetime.now(CHINA_TZ).date().isoformat()
        folder = self.data_dir / "daily_market" / today / qq
        try:
            paths = await self._download_event_images(sources, folder)
            composed = folder / "composed.jpg"
            await asyncio.to_thread(
                market_render.compose,
                paths,
                event.get_sender_name() or qq,
                str(bind.get("code") or ""),
                content,
                datetime.now(CHINA_TZ).strftime("%m-%d"),
                composed,
            )
        except Exception:
            logger.warning("每日市场图片处理失败", exc_info=True)
            return "图片处理失败了，换几张图再试试？"
        result = await self.market.daily_set(
            qq,
            event.get_sender_name() or qq,
            content,
            [str(path) for path in paths],
            str(composed),
        )
        if isinstance(result, str):
            return result
        return "💰 已登记今日市场，感谢您的分享！"

    async def _daily_market_view(self, event: AstrMessageEvent) -> list[Any]:
        entries = await self.market.daily_entries()
        if not entries:
            return [
                event.plain_result(
                    "今天还没有人登记，快来发 /pl 每日市场登记 【内容】（附图）吧！",
                ),
            ]
        items: list[tuple[str, Path, str]] = []
        for entry in entries:
            path = Path(str(entry.get("composed") or ""))
            exists = await asyncio.to_thread(path.exists)
            if exists:
                title = str(entry.get("name") or entry.get("code") or "每日市场")
                items.append((title, path, str(entry.get("code") or "")))
        if not items:
            return [event.plain_result("今天的成图好像还没生成，重新登记一次试试？")]
        try:
            from astrbot.api.message_components import Node, Nodes

            nodes = []
            for title, path, code in items:
                nodes.append(
                    Node(
                        uin="0",
                        name=f"每日市场 · {title}",
                        content=[Image.fromFileSystem(str(path))],
                    ),
                )
                if code:
                    nodes.append(
                        Node(
                            uin="0",
                            name=f"{title} · 星空码",
                            content=[Plain(code)],
                        ),
                    )
            return [event.chain_result([Nodes(nodes)])]
        except Exception:
            logger.info("合并转发不可用，改为连续发送成图", exc_info=True)
            results = []
            for _, path, code in items:
                results.append(event.image_result(str(path)))
                if code:
                    results.append(event.plain_result(code))
            return results

    async def _daily_market_notify(self, event: AstrMessageEvent, argument: str) -> str:
        action = argument.strip().lower()
        if action not in {"on", "off", "status"}:
            return "用法：/pl 每日市场 on|off|status"
        if not event.is_admin():
            return "❌ 每日市场通知开关仅允许管理员操作。"
        if action == "status":
            groups = await self.market.notify_groups()
            state = "开启" if event.unified_msg_origin in groups else "关闭"
            return f"💰 本群的每日市场重置通知：{state}"
        await self.market.set_notify(
            event.unified_msg_origin,
            action == "on",
        )
        return "✅ 已开启本群的重置通知。" if action == "on" else "✅ 已关闭本群的重置通知。"

    # ------------------------------------------------------------ 签到

    async def _auto_sign(self, event: AstrMessageEvent, argument: str) -> str:
        if event.get_group_id() and not event.is_admin():
            return "❌ 自动签到开关仅允许群管理员操作。"
        action = argument.strip().casefold()
        section = self.config.setdefault("signin", {})
        groups = await self.signin.groups()

        if action == "on":
            section["enabled"] = True
            self._save_config()
            if event.unified_msg_origin not in groups:
                groups.append(event.unified_msg_origin)
                await self.signin.set_groups(groups)
            hour, minute = self.signin.run_time()
            return f"✅ 已开启自动签到，每天 {hour:02d}:{minute:02d} 执行。"
        if action == "off":
            section["enabled"] = False
            self._save_config()
            if event.unified_msg_origin in groups:
                groups.remove(event.unified_msg_origin)
                await self.signin.set_groups(groups)
            return "✅ 已关闭自动签到。"
        if action == "status":
            enabled = self.signin.enabled()
            hour, minute = self.signin.run_time()
            total = sum(len(rows) for rows in (await self._bindings()).values())
            return (
                f"自动签到：{'开启' if enabled else '关闭'}\n"
                f"执行时间：{hour:02d}:{minute:02d}\n"
                f"绑定账号总数：{total}"
            )
        return "用法：/pl 自动签到 on|off|status"

    async def _sign_all(self, event: AstrMessageEvent) -> str:
        if not event.is_admin():
            return "❌ 全量签到仅允许管理员操作。"
        result = await self.signin.run_all(notify=False)
        text = str(result.get("text") or "").strip()
        return "📝 全量签到已执行\n" + text

    async def _manual_sign(self, event: AstrMessageEvent) -> str:
        qq = event.get_sender_id()
        rows = (await self._bindings()).get(qq) or []
        if not rows:
            return "还没有绑定账号，先发 /pl 扫码绑定。"

        lines = ["📝 米游社签到结果", "社区签到："]
        activity_lines: list[str] = []
        error_lines: list[str] = []
        async with httpx.AsyncClient(timeout=30.0, follow_redirects=True) as client:
            for index, row in enumerate(rows, start=1):
                cookie = Miyoushe.build_cookie(
                    str(row.get("stuid") or ""),
                    str(row.get("stoken") or ""),
                    str(row.get("mid") or ""),
                )
                try:
                    success, message = await self.api.sign_in(client, cookie)
                except Exception:
                    success, message = False, "请求异常"
                    logger.warning("手动签到请求失败", exc_info=True)
                mark = "✅" if success else "❌"
                lines.append(f"{index}. {mark} {message}")

                activity = await self.activity.sign_user(client, str(qq), [row])
                for name, value in activity["activities"].items():
                    ok = value == "ok"
                    skip = value == "skip"
                    symbol = "✅" if ok else ("⏭️" if skip else "❌")
                    text = (
                        "签到成功"
                        if ok
                        else ("今天已经签过了" if skip else value.removeprefix("fail:"))
                    )
                    activity_lines.append(f"{index}. {name} {symbol} {text}")
                error_lines.extend(activity["errors"])
        if activity_lines:
            lines.extend(["", "活动签到：", *activity_lines])
        if error_lines:
            lines.extend(["", "异常：" + "；".join(error_lines[:4])])
        return "\n".join(lines)

    async def _status_text(self) -> str:
        owner = await self.get_kv_data("loop_owner", {})
        owner_id = str(owner.get("id") or "无") if isinstance(owner, dict) else "无"
        beat = float(owner.get("ts") or 0) if isinstance(owner, dict) else 0
        beat_text = (
            datetime.fromtimestamp(beat, tz=CHINA_TZ).strftime("%m-%d %H:%M:%S")
            if beat
            else "无"
        )
        running = bool(self._loop_task and not self._loop_task.done())
        return "\n".join(
            [
                f"版本：{self._version()}",
                f"当前实例：{self._instance_id or '尚未启动'}",
                f"后台任务：{'运行中' if running else '未运行'}",
                f"循环持有者：{owner_id}",
                f"心跳时间：{beat_text}",
                f"循环代号：{self._generation}",
            ],
        )

    # ------------------------------------------------------------ 友邻

    def _neighbor_text(self, argument: str) -> str:
        data = self.neighbors.load()
        if not data:
            return "还没有友邻数据，先往 data/neighbors.json 里加吧。"
        name = argument.strip()
        if not name:
            today = self.neighbors.game_date()
            lines = ["🧑‍🌾 友邻列表（发 /pl 友邻 名字 看详情）"]
            for key in data:
                lines.append(f"· {key}")
            lines.append("")
            lines.extend(self.neighbors.daily_lines(today))
            return "\n".join(lines)

        info = self.neighbors.detail(name)
        if not info:
            return f"没找到友邻「{name}」，发 /pl 友邻 看看名单。"
        likes = "、".join(str(item) for item in info.get("likes") or [])
        tags = "、".join(str(item) for item in info.get("tags") or [])
        dislikes = "、".join(str(item) for item in info.get("dislikes") or [])
        today = self.neighbors.game_date()
        gift = self.neighbors.pick_gift(info, today)
        lines = [f"🧑‍🌾 {info['name']}"]
        if info.get("source"):
            lines.append(f"来源：{info['source']}")
        gifts = info.get("gifts") or []
        if gifts:
            slots = []
            for slot in gifts:
                options = slot if isinstance(slot, list) else [slot]
                slots.append(" / ".join(str(item) for item in options if item))
            lines.append("轮流推荐：" + " ⇄ ".join(slots))
        if likes:
            lines.append(f"喜爱礼物：{likes}")
        if tags:
            lines.append(f"好感词条：{tags}")
        if dislikes:
            lines.append(f"反感词条：{dislikes}")
        if gift:
            lines.append(f"今天推荐送：{gift}")
        return "\n".join(lines)

    async def _daily_switch(self, event: AstrMessageEvent, argument: str) -> str:
        if event.get_group_id() and not event.is_admin():
            return "❌ 每日推荐开关仅允许群管理员操作。"
        action = argument.strip().casefold()
        section = self.config.setdefault("daily", {})
        groups = await self.neighbors.groups()

        if action == "on":
            section["enabled"] = True
            self._save_config()
            if event.unified_msg_origin not in groups:
                groups.append(event.unified_msg_origin)
                await self.neighbors.set_groups(groups)
            hour, minute = self.neighbors.run_time()
            return f"✅ 已开启每日送礼推荐，每天 {hour:02d}:{minute:02d} 播报。"
        if action == "off":
            section["enabled"] = False
            self._save_config()
            if event.unified_msg_origin in groups:
                groups.remove(event.unified_msg_origin)
                await self.neighbors.set_groups(groups)
            return "✅ 已关闭本群的每日推荐。"
        if action == "status":
            hour, minute = self.neighbors.run_time()
            return (
                f"每日推荐：{'开启' if self.neighbors.enabled() else '关闭'}\n"
                f"时间：{hour:02d}:{minute:02d}\n"
                f"订阅群数：{len(groups)}"
            )
        if action in {"test", "测试"}:
            today = datetime.now(CHINA_TZ).date()
            lines = self.neighbors.daily_lines(today)
            if len(lines) <= 1:
                return "还没有友邻数据，先往 data/neighbors.json 里加吧。"
            await self.context.send_message(
                event.unified_msg_origin,
                MessageChain([Plain("\n".join(lines))]),
            )
            return "🧪 已发送今日推荐（测试，不影响正式播报）。"
        return "用法：/pl daily on|off|status|test"

    # ------------------------------------------------------------ 资讯

    async def _news(self, event: AstrMessageEvent, argument: str):
        tokens = argument.split()
        action = tokens[0].casefold() if tokens else ""
        index_arg = tokens[1] if len(tokens) > 1 else ""
        subs = await self.news.subscriptions()
        umo = event.unified_msg_origin

        if action in {"doctor", "诊断", "自检"}:
            if event.get_group_id() and not event.is_admin():
                yield event.plain_result("❌ 自检仅允许群管理员操作。")
                return
            items = await self.news.latest(5)
            if not items:
                yield event.plain_result("❌ 两个源都没抓到内容，检查服务器网络。")
                return
            lines = [f"🩺 资讯自检：抓到 {len(items)} 条"]
            for index, item in enumerate(items, start=1):
                created = int(item.get("created_at") or 0)
                when = (
                    datetime.fromtimestamp(created, tz=CHINA_TZ).strftime("%m-%d %H:%M")
                    if created
                    else "无时间"
                )
                body_len = len(str(item.get("content") or ""))
                lines.append(
                    f"{index}. [{item.get('source')}] {item.get('title') or '（无标题）'}"
                    f" | {when} | 正文 {body_len} 字",
                )
            yield event.plain_result("\n".join(lines))
            return

        if action in {"list", "列表"}:
            items = await self.news.latest(5)
            if not items:
                yield event.plain_result("没抓到资讯，可能接口暂时不通。")
                return
            if not index_arg:
                lines = [f"📋 最近 {len(items)} 条资讯"]
                for index, item in enumerate(items, start=1):
                    lines.append(
                        f"{index}. [{item.get('source') or '米游社'}] "
                        f"{item.get('title') or '（无标题）'}",
                    )
                lines.append("发 /pl news list <序号> 可以单独出一张图。")
                yield event.plain_result("\n".join(lines))
                return
            if not index_arg.isdigit():
                yield event.plain_result("用法：/pl news list <1-5>")
                return
            yield event.plain_result(f"🧪 正在渲染第 {index_arg} 条…")
            ok, title = await self.news.send_index(umo, int(index_arg))
            if ok:
                yield event.plain_result(f"🧪 第 {index_arg} 条已发送：{title}")
            else:
                yield event.plain_result("❌ 发送失败，序号超出范围或渲染出错。")
            return

        if action in {"", "status"}:
            yield event.plain_result(
                f"资讯推送：{'本群已订阅' if umo in subs else '本群未订阅'}\n"
                f"已订阅群数：{len(subs)}",
            )
            return
        if action in {"on", "off", "test"} and event.get_group_id() and not event.is_admin():
            yield event.plain_result("❌ 资讯开关仅允许群管理员操作。")
            return
        if action == "on":
            if umo not in subs:
                subs.append(umo)
                await self.put_kv_data(KV_SUBS, subs)
            yield event.plain_result("✅ 本群已订阅星布谷地资讯。")
            return
        if action == "off":
            if umo in subs:
                subs.remove(umo)
                await self.put_kv_data(KV_SUBS, subs)
            yield event.plain_result("✅ 已取消本群资讯推送。")
            return
        if action == "test":
            yield event.plain_result("🧪 正在抓取最新资讯…")
            count = await self.news.push_once(test=True, umo=umo)
            if count:
                yield event.plain_result(f"🧪 已推送 {count} 条测试资讯。")
            else:
                yield event.plain_result("没有抓到新资讯，可能接口暂时不通。")
            return
        yield event.plain_result("用法：/pl news on|off|status|test|list [1-5]")

    # ------------------------------------------------------------ 图鉴

    def _image_path(self, key: str) -> str:
        directory = Path(__file__).resolve().parent / "images" / key
        if not directory.exists():
            return ""
        files = [
            path
            for path in directory.iterdir()
            if path.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}
        ]
        if not files:
            return ""
        return str(random.choice(files))

    def _image_paths(self, key: str) -> list[str]:
        directory = Path(__file__).resolve().parent / "images" / key
        if not directory.exists():
            return []
        return [
            str(path)
            for path in sorted(directory.iterdir())
            if path.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}
        ]

    def _flower_chart_path(self, query: str) -> str:
        """按花名模糊匹配杂交图，支持简称（大花马 → 大花马齿苋）。"""
        query = "".join(str(query or "").split()).casefold()
        if not query:
            return ""
        directory = Path(__file__).resolve().parent / "images" / "鲜花杂交"
        charts = {
            path.stem: path
            for path in directory.iterdir()
            if path.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}
            and not path.stem.startswith("鲜花杂交-")
            and "合集" not in path.stem
        }
        for name, path in charts.items():
            if name.casefold() == query:
                return str(path)
        for name, path in charts.items():
            lowered = name.casefold()
            if lowered.startswith(query) or query in lowered:
                return str(path)
        def is_subsequence(short: str, long: str) -> bool:
            iterator = iter(long)
            return all(char in iterator for char in short)
        for name, path in charts.items():
            if is_subsequence(query, name.casefold()):
                return str(path)
        return ""

    def _flower_chart_list(self) -> str:
        directory = Path(__file__).resolve().parent / "images" / "鲜花杂交"
        names = sorted(
            path.stem
            for path in directory.iterdir()
            if path.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}
            and not path.stem.startswith("鲜花杂交-")
            and "合集" not in path.stem
        )
        if not names:
            return "ℹ️ 还没有配置杂交图。"
        body = "、".join(names)
        return f"🌸 现有杂交图：{body}\n用法：/pl 杂交 花名，支持简称，比如 /pl 杂交 大花马"

    def _flower_chart_overview(self) -> str:
        base = Path(__file__).resolve().parent / "images" / "鲜花杂交"
        for suffix in (".png", ".jpg", ".jpeg", ".webp"):
            path = base / f"鲜花杂交合集{suffix}"
            if path.exists():
                return str(path)
        return ""





























