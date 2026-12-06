"""星布谷地米游社活动签到（luna 接口）。"""

from __future__ import annotations

from typing import Any

import httpx
from astrbot.api import logger

from .miyoushe import GAME_BIZ, Miyoushe, MiyousheError

KV_COOKIES = "activity_cookies"
DEFAULT_ACT_ID = "e202611241658231"


class ActivityService:
    def __init__(self, plugin: Any, api: Miyoushe) -> None:
        self.plugin = plugin
        self.api = api

    # ------------------------------------------------------------ 配置

    def activities(self) -> list[dict[str, str]]:
        value = self.plugin.config.get("signin")
        rows = (value or {}).get("activities") if isinstance(value, dict) else []
        result: list[dict[str, str]] = []
        for row in rows if isinstance(rows, list) else []:
            if not isinstance(row, dict):
                continue
            act_id = str(row.get("act_id") or "").strip()
            if not act_id:
                continue
            result.append(
                {
                    "name": str(row.get("name") or act_id).strip(),
                    "act_id": act_id,
                    "signgame": str(row.get("signgame") or "hyg").strip(),
                    "game_biz": str(row.get("game_biz") or GAME_BIZ).strip(),
                },
            )
        return result

    # ------------------------------------------------------------ Cookie

    async def cookies(self) -> dict[str, str]:
        value = await self.plugin.get_kv_data(KV_COOKIES, {})
        return value if isinstance(value, dict) else {}

    async def cookie_of(self, qq: str) -> str:
        return str((await self.cookies()).get(str(qq)) or "")

    async def set_cookie(self, qq: str, cookie: str) -> None:
        data = await self.cookies()
        data[str(qq)] = cookie
        await self.plugin.put_kv_data(KV_COOKIES, data)

    async def clear_cookie(self, qq: str) -> bool:
        data = await self.cookies()
        if str(qq) not in data:
            return False
        data.pop(str(qq), None)
        await self.plugin.put_kv_data(KV_COOKIES, data)
        return True

    # ------------------------------------------------------------ 单个账号

    async def sign_account(
        self,
        client: httpx.AsyncClient,
        row: dict[str, Any],
        web_cookie: str,
    ) -> dict[str, Any]:
        result: dict[str, Any] = {"activities": {}, "errors": []}
        activities = self.activities()
        if not activities:
            return result

        cookie = web_cookie.strip()
        cookie = cookie.replace("\r", "").replace("\n", "")
        if cookie:
            # 网页 Cookie 已经带登录态时不要再混入扫码账号的 stoken，
            # 否则两个账号的凭证拼在一起会被服务端判为无效。
            has_login = any(
                f"{key}=" in cookie
                for key in ("cookie_token_v2", "cookie_token", "ltoken_v2", "ltoken")
            )
            if not has_login:
                additions = {
                    "stoken": str(row.get("stoken") or ""),
                    "stuid": str(row.get("stuid") or ""),
                    "mid": str(row.get("mid") or ""),
                }
                for key, value in additions.items():
                    if value and f"{key}=" not in cookie:
                        cookie += f";{key}={value}"
            elif "cookie_token=" not in cookie or "ltoken=" not in cookie:
                # 只有 v2 时，用扫码 stoken 换 v1 ltoken / cookie_token。
                # 换之前先确认 stoken 和网页 Cookie 是同一个米游社账号。
                stoken = str(row.get("stoken") or "")
                mid = str(row.get("mid") or "")
                if stoken:
                    ltuid = Miyoushe.cookie_value(
                        cookie,
                        "ltuid_v2",
                        "ltuid",
                        "account_id_v2",
                        "account_id",
                    )
                    try:
                        info = await self.api.cookie_account_info(client, stoken, mid)
                        stoken_uid = str(info.get("uid") or "")
                        same_account = stoken_uid in {"", ltuid}
                        if not same_account:
                            logger.warning(
                                "活动签到：扫码账号 %s 与 Cookie 账号 %s 不一致，跳过换票",
                                stoken_uid or "未知",
                                ltuid or "未知",
                            )
                    except Exception:
                        logger.warning("活动签到：stoken 校验失败，跳过换票", exc_info=True)
                        same_account = False
                    if same_account:
                        if "cookie_token=" not in cookie:
                            try:
                                payload = await self.api.exchange_token(
                                    client,
                                    stoken,
                                    mid,
                                    4,
                                )
                                token = payload.get("token")
                                if token:
                                    cookie += f";cookie_token={token}"
                            except Exception:
                                logger.debug("换 v1 cookie_token 失败", exc_info=True)
                        if "ltoken=" not in cookie:
                            try:
                                payload = await self.api.exchange_token(
                                    client,
                                    stoken,
                                    mid,
                                    2,
                                )
                                token = payload.get("token")
                                if token:
                                    cookie += f";ltoken={token}"
                            except Exception:
                                logger.debug("换 v1 ltoken 失败", exc_info=True)
        else:
            cookie = await self.api.stoken_cookie(
                client,
                str(row.get("stuid") or ""),
                str(row.get("stoken") or ""),
                str(row.get("mid") or ""),
            )
        uid = str(row.get("game_uid") or "")
        region = str(row.get("region") or "")
        names = [
            part.split("=", 1)[0].strip()
            for part in cookie.split(";")
            if "=" in part
        ]
        logger.info("活动签到 Cookie 字段：%s", ", ".join(sorted(set(names))))
        for activity in activities:
            name = activity["name"]
            try:
                await self.api.luna_home(
                    client,
                    activity["act_id"],
                    activity["signgame"],
                    cookie,
                )
                if not uid or not region:
                    roles = await self.api.game_roles(
                        client,
                        cookie,
                        activity.get("game_biz") or GAME_BIZ,
                    )
                    if not roles:
                        result["activities"][name] = "fail:没有查到星布谷地角色"
                        result["errors"].append(f"{name}：没有查到星布谷地角色")
                        continue
                    uid = str(roles[0].get("game_uid") or "")
                    region = str(roles[0].get("region") or "")
                    row["game_uid"] = uid
                    row["region"] = region
                info = None
                last_error = None
                candidates = [uid]
                account_id = Miyoushe.cookie_value(
                    cookie,
                    "ltuid_v2",
                    "ltuid",
                    "account_id_v2",
                    "account_id",
                )
                if account_id and account_id != uid:
                    candidates.append(account_id)
                for candidate in candidates:
                    try:
                        info = await self.api.luna_info(
                            client,
                            activity["act_id"],
                            activity["signgame"],
                            cookie,
                            candidate,
                            region,
                        )
                        uid = candidate
                        break
                    except MiyousheError as exc:
                        last_error = exc
                        continue
                if info is None:
                    raise last_error or MiyousheError("活动接口未返回数据")
                if bool(info.get("is_sign") or info.get("isSign")):
                    result["activities"][name] = "skip"
                    continue
                ok, message = await self.api.luna_sign(
                    client,
                    activity["act_id"],
                    activity["signgame"],
                    cookie,
                    uid,
                    region,
                )
                result["activities"][name] = "ok" if ok else f"fail:{message}"
                if not ok:
                    result["errors"].append(f"{name}：{message}")
            except MiyousheError as exc:
                text = str(exc)
                if "-100" in text or "登录" in text:
                    text = "凭证无效，需要绑定米游社网页 Cookie"
                result["activities"][name] = f"fail:{text}"
                result["errors"].append(f"{name}：{text}")
            except Exception as exc:
                logger.warning("活动签到异常：%s", name, exc_info=True)
                result["activities"][name] = f"fail:{exc}"
                result["errors"].append(f"{name}：{exc}")
        return result

    async def sign_user(
        self,
        client: httpx.AsyncClient,
        qq: str,
        rows: list[dict[str, Any]],
    ) -> dict[str, Any]:
        cookie = await self.cookie_of(qq)
        merged: dict[str, Any] = {"activities": {}, "errors": []}
        for row in rows:
            result = await self.sign_account(client, row, cookie)
            merged["activities"].update(result["activities"])
            merged["errors"].extend(result["errors"])
        return merged
