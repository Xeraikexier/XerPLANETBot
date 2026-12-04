"""每日签到：社区签到 + 活动签到，串行执行、分开统计。"""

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
KV_COOKIES = "activity_cookies"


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

    async def activity_cookies(self) -> dict[str, str]:
        result: dict[str, str] = {}
        value = self.section().get("activity_cookies")
        rows = value if isinstance(value, list) else []
        for row in rows:
            if not isinstance(row, dict):
                continue
            qq = str(row.get("qq") or "").strip()
            cookie = str(row.get("cookie") or "").strip()
            if qq and cookie:
                result[qq] = cookie
        stored = await self.plugin.get_kv_data(KV_COOKIES, {})
        if isinstance(stored, dict):
            for qq, cookie in stored.items():
                if str(qq).strip() and str(cookie).strip():
                    result[str(qq).strip()] = str(cookie).strip()
        return result

    async def save_cookie(self, qq: str, cookie: str) -> None:
        stored = await self.plugin.get_kv_data(KV_COOKIES, {})
        data = stored if isinstance(stored, dict) else {}
        data[str(qq)] = cookie
        await self.plugin.put_kv_data(KV_COOKIES, data)

    def activities(self) -> list[dict[str, str]]:
        value = self.section().get("activities")
        rows = value if isinstance(value, list) else []
        result = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            act_id = str(row.get("act_id") or "").strip()
            signgame = str(row.get("signgame") or "hyg").strip()
            if act_id:
                result.append(
                    {
                        "name": str(row.get("name") or act_id).strip(),
                        "act_id": act_id,
                        "signgame": signgame,
                        "game_biz": str(row.get("game_biz") or "hyg_cn").strip(),
                    },
                )
        return result

    async def bindings(self) -> dict[str, list[dict[str, Any]]]:
        value = await self.plugin.get_kv_data(KV_BINDINGS, {})
        return value if isinstance(value, dict) else {}

    async def groups(self) -> list[str]:
        value = await self.plugin.get_kv_data(KV_GROUPS, [])
        return [str(item) for item in value] if isinstance(value, list) else []

    async def set_groups(self, groups: list[str]) -> None:
        await self.plugin.put_kv_data(KV_GROUPS, groups)

    # ------------------------------------------------------------ 换票

    async def _ltoken(
        self,
        client: httpx.AsyncClient,
        row: dict[str, Any],
    ) -> tuple[str, str]:
        cached_ltoken = str(row.get("ltoken") or "")
        cached_uid = str(row.get("ltuid") or "")
        cached_at = float(row.get("ltoken_at") or 0)
        now = datetime.now(CHINA_TZ).timestamp()
        if cached_ltoken and cached_uid and now - cached_at < 86400:
            return cached_ltoken, cached_uid
        ltoken, ltuid = await self.api.get_ltoken(
            client,
            str(row.get("stoken") or ""),
            str(row.get("mid") or ""),
            str(row.get("stuid") or ""),
        )
        row["ltoken"] = ltoken
        row["ltuid"] = ltuid
        row["ltoken_at"] = now
        return ltoken, ltuid

    # ------------------------------------------------------------ 单个账号

    async def sign_row(
        self,
        client: httpx.AsyncClient,
        row: dict[str, Any],
        web_cookie: str = "",
    ) -> dict[str, Any]:
        result: dict[str, Any] = {
            "community": "",
            "activities": {},
            "errors": [],
        }
        cookie = Miyoushe.build_cookie(
            str(row.get("stuid") or ""),
            str(row.get("stoken") or ""),
            str(row.get("mid") or ""),
        )
        try:
            ok, message = await self.api.sign_in(client, cookie)
            result["community"] = "ok" if ok else f"fail:{message}"
        except Exception:
            logger.warning("社区签到请求异常", exc_info=True)
            result["community"] = "fail:请求异常"

        activities = self.activities()
        if not activities:
            return result
        if not web_cookie:
            result["errors"].append("未配置活动 Cookie，跳过活动签到")
            return result
        ltoken = self.api.cookie_value(web_cookie, "ltoken", "ltoken_v2")
        ltuid = self.api.cookie_value(web_cookie, "ltuid", "ltuid_v2", "account_id")
        if not ltoken or not ltuid:
            result["errors"].append("活动 Cookie 缺少 ltoken/ltuid")
            return result
        row["ltoken"] = ltoken
        row["ltuid"] = ltuid
        row["ltoken_at"] = datetime.now(CHINA_TZ).timestamp()

        cookie_token = self.api.cookie_value(
            web_cookie,
            "cookie_token",
            "cookie_token_v2",
        )
        if not cookie_token:
            try:
                cookie_token = await self.api.get_cookie_token(
                    client,
                    str(row.get("stoken") or ""),
                    str(row.get("mid") or ""),
                )
                row["cookie_token"] = cookie_token
            except Exception as exc:
                logger.warning("补 cookie_token 失败：%s", exc)

        game_uid = str(row.get("game_uid") or "")
        region = str(row.get("region") or "")
        if not game_uid or not region:
            try:
                roles = await self.api.game_roles(
                    client,
                    web_cookie,
                    activities[0].get("game_biz", "hyg_cn"),
                )
                if roles:
                    game_uid = str(roles[0].get("game_uid") or "")
                    region = str(roles[0].get("region") or "")
                    row["game_uid"] = game_uid
                    row["region"] = region
            except Exception as exc:
                logger.warning("角色查询失败：%s", exc)
        if not game_uid:
            result["errors"].append("未查到游戏角色（uid/区服），活动签到跳过")
            return result

        for activity in activities:
            name = activity["name"]
            try:
                info = await self.api.activity_info(
                    client,
                    activity["act_id"],
                    activity["signgame"],
                    ltoken,
                    ltuid,
                    game_uid,
                    region,
                    cookie_token,
                    web_cookie,
                    cookie,
                )
                signed = bool(info.get("is_sign") or info.get("isSign"))
                if signed:
                    result["activities"][name] = "skip"
                    continue
                ok, message = await self.api.activity_sign(
                    client,
                    activity["act_id"],
                    activity["signgame"],
                    ltoken,
                    ltuid,
                    game_uid,
                    region,
                    cookie_token,
                    web_cookie,
                    cookie,
                )
                result["activities"][name] = "ok" if ok else f"fail:{message}"
                if not ok:
                    result["errors"].append(f"{name}：{message}")
            except Exception as exc:
                logger.warning("活动签到异常：%s", name, exc_info=True)
                result["activities"][name] = f"fail:{exc}"
                result["errors"].append(f"{name}：{exc}")
            await asyncio.sleep(random.uniform(2, 5))
        return result

    # ------------------------------------------------------------ 批量

    async def run_all(self, notify: bool = True) -> dict[str, Any]:
        users = await self.bindings()
        total_users = sum(1 for rows in users.values() if rows)
        total_accounts = sum(len(rows) for rows in users.values())
        community = {"ok": 0, "skip": 0, "fail": 0}
        activity_stats: dict[str, dict[str, int]] = {
            item["name"]: {"ok": 0, "skip": 0, "fail": 0} for item in self.activities()
        }
        errors: list[str] = []

        cookies = await self.activity_cookies()
        async with httpx.AsyncClient(timeout=30.0, follow_redirects=True) as client:
            for qq, rows in users.items():
                web_cookie = cookies.get(str(qq), "")
                for index, row in enumerate(rows, start=1):
                    result = await self.sign_row(client, row, web_cookie)
                    community_value = str(result["community"])
                    if community_value == "ok":
                        community["ok"] += 1
                    elif community_value.startswith("fail"):
                        community["fail"] += 1
                        errors.append(
                            f"{row.get('name') or '账号'}{index} 社区：{community_value[5:]}",
                        )
                    for name, value in result["activities"].items():
                        bucket = activity_stats.setdefault(name, {"ok": 0, "skip": 0, "fail": 0})
                        if value == "ok":
                            bucket["ok"] += 1
                        elif value == "skip":
                            bucket["skip"] += 1
                        else:
                            bucket["fail"] += 1
                    errors.extend(result["errors"])
                    await asyncio.sleep(random.uniform(3, 8))

        await self.plugin.put_kv_data(KV_BINDINGS, users)

        lines = [
            "米游社自动签到已执行",
            f"用户数：{total_users}",
            f"账号数：{total_accounts}",
            "社区签到：成功 {ok} / 已签 {skip} / 失败 {fail}".format(
                ok=community["ok"],
                skip=community["skip"],
                fail=community["fail"],
            ),
        ]
        for name, stats in activity_stats.items():
            lines.append(
                f"活动「{name}」：成功 {stats['ok']} / 已签 {stats['skip']} / 失败 {stats['fail']}",
            )
        if errors:
            lines.append("异常：" + "；".join(errors[:6]))
        summary = "\n".join(lines)

        if notify:
            for umo in await self.groups():
                try:
                    await self.plugin.context.send_message(umo, MessageChain([Plain(summary)]))
                except Exception:
                    logger.warning("签到汇总发送失败：%s", umo, exc_info=True)
        return {
            "users": total_users,
            "accounts": total_accounts,
            "community": community,
            "activities": activity_stats,
            "errors": errors,
            "text": summary,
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
