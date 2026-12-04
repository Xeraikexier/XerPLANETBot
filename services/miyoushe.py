"""米游社接口：扫码登录、社区签到、星布谷地官方版区与官网资讯。"""

from __future__ import annotations

import asyncio
import hashlib
import json
import random
import re
import time
from datetime import UTC, datetime, timedelta, timezone
from typing import Any
from urllib.parse import quote

import httpx
from astrbot.api import logger

BBS_API = "https://bbs-api.miyoushe.com"
PASSPORT_API = "https://passport-api.mihoyo.com"
QR_CREATE_URL = f"{PASSPORT_API}/account/ma-cn-passport/app/createQRLogin"
QR_QUERY_URL = f"{PASSPORT_API}/account/ma-cn-passport/app/queryQRLoginStatus"
SIGN_IN_URL = f"{BBS_API}/apihub/app/api/signIn"
LTOKEN_URL = "https://api-takumi.mihoyo.com/auth/api/getLTokenBySToken"
WEB_SALT = "G1ktdwFL4IyGkHuuWSmz0wUe9Db9scyK"
APP_VERSION = "2.109.0"
LUNA_BASE = "https://api-takumi.mihoyo.com/event/luna"
BINDING_URL = "https://api-takumi.mihoyo.com/binding/api/getUserGameRolesByCookie"
COOKIE_TOKEN_URL = "https://api-takumi.mihoyo.com/auth/api/getCookieAccountInfoBySToken"

CHINA_TZ = timezone(timedelta(hours=8))

OFFICIAL_FORUM_ID = 949
GIDS = 10
GAME_BIZ = "hyg_cn"

PASSPORT_APP_ID = "bll8iq97cem8"
PASSPORT_APP_VERSION = "2.90.1"
PASSPORT_APP_UA = f"Mozilla/5.0 miHoYoBBS/{PASSPORT_APP_VERSION} Capture/2.2.0"
BBS_VERSION = "2.106.2"
PASSPORT_X4_SALT = "xV8v4Qu54lUKrEYFZkJhB8cuOh9Asafs"
BBS_SALT = "idMMaGYmVgPzh3wxmWudUXKUPGidO7GM"
BBS_X6_SALT = "t0qEgfub6cvueAPgR5m9aQWWVciEer7v"

MIYOUSHE_UA = (
    "Mozilla/5.0 (Linux; Android 12; MI 6) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Mobile Safari/537.36 miHoYoBBS/" + BBS_VERSION
)

# 官网（planet.mihoyo.com）资讯接口
PLANET_APP_ID = "26702175a73c4f67"
PLANET_CONTENT_URL = (
    "https://act-api-takumi-static.mihoyo.com/content_v2_user/app/"
    f"{PLANET_APP_ID}/getContentList"
)


def _md5(text: str) -> str:
    return hashlib.md5(text.encode("utf-8")).hexdigest()


def ds_v1(salt: str, query: str = "", body: str = "") -> str:
    t = str(int(time.time()))
    r = str(random.randint(100001, 200000))
    sign = _md5(f"salt={salt}&t={t}&r={r}&b={body}&q={query}")
    return f"{t},{r},{sign}"


def ds_v2(salt: str, body: str = "", query: str = "") -> str:
    t = str(int(time.time()))
    r = str(random.randint(100001, 200000))
    sign = _md5(f"salt={salt}&t={t}&r={r}&b={body}&q={query}")
    return f"{t},{r},{sign}"


def ds_x4(body: str = "", query: str = "") -> str:
    t = str(int(time.time()))
    r = str(random.randint(100000, 200000))
    sign = _md5(f"salt={PASSPORT_X4_SALT}&t={t}&r={r}&b={body}&q={query}")
    return f"{t},{r},{sign}"


def _cookie_value(cookie: str, *names: str) -> str:
    for name in names:
        match = re.search(rf"(?:^|;\s*){re.escape(name)}=([^;]+)", cookie or "")
        if match:
            return match.group(1).strip()
    return ""


class MiyousheError(RuntimeError):
    pass


class Miyoushe:
    def __init__(self, device_id: str = "") -> None:
        self.device_id = device_id or str(random.randint(10**17, 10**18 - 1))

    # ------------------------------------------------------------ 扫码登录

    def _passport_headers(self, body: str) -> dict[str, str]:
        return {
            "User-Agent": PASSPORT_APP_UA,
            "Accept": "*/*",
            "Accept-Language": "zh-cn",
            "x-rpc-client_type": "3",
            "x-rpc-app_version": PASSPORT_APP_VERSION,
            "x-rpc-device_id": self.device_id,
            "x-rpc-game_biz": "bbs_cn",
            "x-rpc-app_id": PASSPORT_APP_ID,
            "x-rpc-sdk_version": PASSPORT_APP_VERSION,
            "x-rpc-device_model": "Mi 14",
            "x-rpc-device_name": "Mihoyo Capture",
            "x-rpc-account_version": PASSPORT_APP_VERSION,
            "DS": ds_x4(body=body),
            "Content-Type": "application/json; charset=UTF-8",
        }

    async def create_qr(self, client: httpx.AsyncClient) -> tuple[str, str]:
        response = await client.post(
            QR_CREATE_URL,
            headers=self._passport_headers("{}"),
            json={},
        )
        data = response.json()
        if data.get("retcode") != 0:
            raise MiyousheError(f"{data.get('message')}({data.get('retcode')})")
        payload = data.get("data") or {}
        url = str(payload.get("url") or "")
        ticket = str(payload.get("ticket") or "")
        if not url or not ticket:
            raise MiyousheError("二维码接口没有返回 url/ticket")
        return url, ticket

    async def wait_qr(
        self,
        client: httpx.AsyncClient,
        ticket: str,
        wait_seconds: float = 60.0,
    ) -> dict[str, str]:
        started = time.time()
        while time.time() - started < wait_seconds:
            body = f'{{"ticket":"{ticket}"}}'
            response = await client.post(
                QR_QUERY_URL,
                headers=self._passport_headers(body),
                json={"ticket": ticket},
            )
            data = response.json()
            if data.get("retcode") != 0:
                raise MiyousheError(f"{data.get('message')}({data.get('retcode')})")
            payload = data.get("data") or {}
            if str(payload.get("status") or "") == "Confirmed":
                user = payload.get("user_info") or {}
                tokens = payload.get("tokens") or []
                stoken = str(tokens[0].get("token") or "") if tokens else ""
                mid = str(user.get("mid") or "")
                stuid = str(user.get("aid") or "")
                if not stoken or not mid or not stuid:
                    raise MiyousheError("扫码结果缺少 stoken/mid/stuid")
                return {"stoken": stoken, "mid": mid, "stuid": stuid}
            await asyncio.sleep(2)
        raise TimeoutError("扫码超时")

    # ------------------------------------------------------------ 活动签到

    async def get_ltoken(
        self,
        client: httpx.AsyncClient,
        stoken: str,
        mid: str,
        stuid: str = "",
    ) -> tuple[str, str]:
        """用 stoken 换取活动接口需要的 ltoken/ltuid。"""

        headers = {
            "Accept": "application/json, text/plain, */*",
            "User-Agent": (
                "Mozilla/5.0 (Linux; Android 12; Unspecified Device) "
                f"AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 "
                f"Chrome/103.0.5060.129 Mobile Safari/537.36 miHoYoBBS/{APP_VERSION}"
            ),
            "x-rpc-app_version": APP_VERSION,
            "x-rpc-client_type": "5",
            "Origin": "https://webstatic.mihoyo.com",
            "Referer": "https://webstatic.mihoyo.com/",
            "Accept-Language": "zh-CN,en-US;q=0.8",
            "X-Requested-With": "com.mihoyo.hyperion",
            "Connection": "keep-alive",
            "x-rpc-device_id": self.device_id,
            "Cookie": f"stoken={stoken}; mid={mid}",
        }
        # DS 里的 q 必须和实际查询串完全一致，手动拼一次避免二次编码。
        query = "stoken=" + quote(stoken, safe="")
        headers["DS"] = ds_x4(query=query)
        response = await client.get(f"{LTOKEN_URL}?{query}", headers=headers)
        data = response.json()
        logger.info("换票响应：%s", json.dumps(data, ensure_ascii=False)[:300])
        if str(data.get("retcode")) != "0":
            # 部分账号/版本只接受 POST，用同样的签名体再试一次。
            try:
                retry = await client.post(
                    LTOKEN_URL,
                    headers={**headers, "Content-Type": "application/json"},
                    json={"stoken": stoken},
                )
                try:
                    retry_data = retry.json()
                except ValueError:
                    retry_data = {}
                logger.info(
                    "换票响应(POST)：%s",
                    json.dumps(retry_data, ensure_ascii=False)[:300],
                )
                if str(retry_data.get("retcode")) == "0":
                    data = retry_data
            except Exception:
                logger.warning("换票 POST 重试失败", exc_info=True)
        payload = data.get("data") or {}
        ltoken = str(payload.get("ltoken") or "")
        ltuid = str(payload.get("uid") or payload.get("ltuid") or stuid or "")
        if str(data.get("retcode")) != "0" or not ltoken:
            raise MiyousheError(
                f"{data.get('message') or '换票失败'}({data.get('retcode')})",
            )
        return ltoken, ltuid

    async def game_roles(
        self,
        client: httpx.AsyncClient,
        cookie: str,
        game_biz: str = "hyg_cn",
    ) -> list[dict[str, Any]]:
        """用网页 Cookie 查该账号在指定游戏下的角色（取 uid / region）。"""

        headers = {
            "Accept": "application/json, text/plain, */*",
            "User-Agent": (
                "Mozilla/5.0 (Linux; Android 12; Unspecified Device) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 "
                f"Chrome/103.0.5060.129 Mobile Safari/537.36 miHoYoBBS/{APP_VERSION}"
            ),
            "x-rpc-app_version": APP_VERSION,
            "x-rpc-client_type": "5",
            "Origin": "https://webstatic.mihoyo.com",
            "Referer": "https://webstatic.mihoyo.com/",
            "X-Requested-With": "com.mihoyo.hyperion",
            "x-rpc-device_id": self.device_id,
            "Cookie": cookie,
        }
        response = await client.get(
            BINDING_URL,
            params={"game_biz": game_biz},
            headers=headers,
        )
        data = response.json()
        logger.info(
            "角色查询响应：%s",
            json.dumps(data, ensure_ascii=False)[:400],
        )
        if str(data.get("retcode")) != "0":
            raise MiyousheError(f"{data.get('message')}({data.get('retcode')})")
        rows = (data.get("data") or {}).get("list") or []
        return [row for row in rows if isinstance(row, dict)]

    async def get_cookie_token(
        self,
        client: httpx.AsyncClient,
        stoken: str,
        mid: str,
    ) -> str:
        """用 stoken 换 cookie_token，活动接口的 Cookie 需要它。"""

        headers = {
            "Accept": "application/json, text/plain, */*",
            "User-Agent": (
                "Mozilla/5.0 (Linux; Android 12; Unspecified Device) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 "
                f"Chrome/103.0.5060.129 Mobile Safari/537.36 miHoYoBBS/{APP_VERSION}"
            ),
            "x-rpc-app_version": APP_VERSION,
            "x-rpc-client_type": "5",
            "Origin": "https://webstatic.mihoyo.com",
            "Referer": "https://webstatic.mihoyo.com/",
            "X-Requested-With": "com.mihoyo.hyperion",
            "x-rpc-device_id": self.device_id,
            "Cookie": f"stoken={stoken}; mid={mid}",
        }
        response = await client.get(
            COOKIE_TOKEN_URL,
            params={"stoken": stoken},
            headers=headers,
        )
        data = response.json()
        payload = data.get("data") or {}
        value = payload.get("cookie_token") or payload.get("cookie_token_v2")
        if not value:
            raise MiyousheError(
                f"{data.get('message') or '换 cookie_token 失败'}({data.get('retcode')})",
            )
        return str(value)

    def _luna_headers(
        self,
        signgame: str,
        ltoken: str,
        ltuid: str,
        query: str = "",
        cookie_token: str = "",
        raw_cookie: str = "",
    ) -> dict[str, str]:
        headers = {
            "Accept": "application/json, text/plain, */*",
            "User-Agent": (
                "Mozilla/5.0 (Linux; Android 12; Unspecified Device) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 "
                f"Chrome/103.0.5060.129 Mobile Safari/537.36 miHoYoBBS/{APP_VERSION}"
            ),
            "x-rpc-app_version": APP_VERSION,
            "x-rpc-client_type": "5",
            "Origin": "https://act.mihoyo.com",
            "Referer": "https://act.mihoyo.com/",
            "Accept-Language": "zh-CN,en-US;q=0.8",
            "X-Requested-With": "com.mihoyo.hyperion",
            "Connection": "keep-alive",
            "x-rpc-device_id": self.device_id,
            "x-rpc-ltoken": ltoken,
            "Cookie": raw_cookie
            or (
                f"ltuid={ltuid};ltoken={ltoken}"
                + (f";cookie_token={cookie_token}" if cookie_token else "")
            ),
            # 新版网页端 salt，DS v1 只签 salt/t/r。
            "DS": ds_v1(WEB_SALT),
        }
        if signgame:
            headers["x-rpc-channel"] = "miyousheluodi"
            headers["x-rpc-signgame"] = signgame
        return headers

    def _app_headers(self, signgame: str, cookie: str) -> dict[str, str]:
        return {
            "User-Agent": MIYOUSHE_UA,
            "Cookie": cookie,
            "x-rpc-client_type": "2",
            "x-rpc-app_version": BBS_VERSION,
            "x-rpc-device_id": self.device_id,
            "x-rpc-signgame": signgame,
            "DS": ds_v1(BBS_SALT),
        }

    async def activity_info_app(
        self,
        client: httpx.AsyncClient,
        act_id: str,
        signgame: str,
        cookie: str,
    ) -> dict[str, Any]:
        """App 端方式：直接用 stoken Cookie 调活动接口。"""

        response = await client.get(
            f"{LUNA_BASE}/info",
            params={"act_id": act_id, "lang": "zh-cn"},
            headers=self._app_headers(signgame, cookie),
        )
        data = response.json()
        logger.info(
            "活动签到 info(App) 响应：%s",
            json.dumps(data, ensure_ascii=False)[:400],
        )
        if str(data.get("retcode")) != "0":
            raise MiyousheError(f"{data.get('message')}({data.get('retcode')})")
        payload = data.get("data") or {}
        return payload if isinstance(payload, dict) else {}

    async def activity_sign_app(
        self,
        client: httpx.AsyncClient,
        act_id: str,
        signgame: str,
        cookie: str,
    ) -> tuple[bool, str]:
        response = await client.post(
            f"{LUNA_BASE}/sign",
            params={"act_id": act_id, "lang": "zh-cn"},
            headers=self._app_headers(signgame, cookie),
            json={},
        )
        data = response.json()
        logger.info(
            "活动签到 sign(App) 响应：%s",
            json.dumps(data, ensure_ascii=False)[:400],
        )
        code = data.get("retcode")
        message = str(data.get("message") or "签到失败")
        if str(code) == "0":
            return True, "签到成功"
        if str(code) in {"-5003", "1008"} or "已签" in message or "重复" in message:
            return True, "今天已经签过了"
        return False, f"{message}({code})"

    async def activity_info(
        self,
        client: httpx.AsyncClient,
        act_id: str,
        signgame: str,
        ltoken: str,
        ltuid: str,
        uid: str = "",
        region: str = "",
        cookie_token: str = "",
        raw_cookie: str = "",
        app_cookie: str = "",
    ) -> dict[str, Any]:
        query = f"act_id={act_id}&lang=zh-cn"
        if uid:
            query += f"&uid={uid}"
        if region:
            query += f"&region={region}"
        url = f"{LUNA_BASE}/{signgame}/info?{query}" if signgame else f"{LUNA_BASE}/info?{query}"
        response = await client.get(
            url,
            headers=self._luna_headers(signgame, ltoken, ltuid, query, cookie_token, raw_cookie),
        )
        data = response.json()
        logger.info("活动签到 info 响应：%s", json.dumps(data, ensure_ascii=False)[:400])
        if str(data.get("retcode")) == "-100" and app_cookie:
            # 网页票不认时，用 App 头 + stoken Cookie 再试一次（同样的 uid/region）。
            retry = await client.get(
                url,
                headers=self._app_headers(signgame, app_cookie),
            )
            retry_data = retry.json()
            logger.info(
                "活动签到 info 响应(App)：%s",
                json.dumps(retry_data, ensure_ascii=False)[:400],
            )
            if str(retry_data.get("retcode")) == "0":
                data = retry_data
        if str(data.get("retcode")) != "0":
            raise MiyousheError(f"{data.get('message')}({data.get('retcode')})")
        payload = data.get("data") or {}
        return payload if isinstance(payload, dict) else {}

    async def activity_sign(
        self,
        client: httpx.AsyncClient,
        act_id: str,
        signgame: str,
        ltoken: str,
        ltuid: str,
        uid: str = "",
        region: str = "",
        cookie_token: str = "",
        raw_cookie: str = "",
        app_cookie: str = "",
    ) -> tuple[bool, str]:
        query = f"act_id={act_id}&lang=zh-cn"
        body: dict[str, str] = {"act_id": act_id}
        if uid:
            body["uid"] = uid
        if region:
            body["region"] = region
        url = f"{LUNA_BASE}/{signgame}/sign?{query}" if signgame else f"{LUNA_BASE}/sign?{query}"
        response = await client.post(
            url,
            headers=self._luna_headers(signgame, ltoken, ltuid, query, cookie_token, raw_cookie),
            json=body,
        )
        data = response.json()
        logger.info("活动签到 sign 响应：%s", json.dumps(data, ensure_ascii=False)[:400])
        if str(data.get("retcode")) == "-100" and app_cookie:
            retry = await client.post(
                url,
                headers=self._app_headers(signgame, app_cookie),
                json=body,
            )
            retry_data = retry.json()
            logger.info(
                "活动签到 sign 响应(App)：%s",
                json.dumps(retry_data, ensure_ascii=False)[:400],
            )
            if str(retry_data.get("retcode")) == "0":
                data = retry_data
        code = data.get("retcode")
        message = str(data.get("message") or "签到失败")
        if str(code) == "0":
            return True, "签到成功"
        if str(code) in {"-5003", "1008"} or "已签" in message or "重复" in message:
            return True, "今天已经签过了"
        return False, f"{message}({code})"

    # ------------------------------------------------------------ 社区签到

    @staticmethod
    def cookie_value(cookie: str, *names: str) -> str:
        return _cookie_value(cookie, *names)

    @staticmethod
    def build_cookie(stuid: str, stoken: str, mid: str) -> str:
        return f"stuid={stuid};stoken={stoken};mid={mid}"

    def _bbs_headers(self, cookie: str, body: str = "") -> dict[str, str]:
        return {
            "Cookie": cookie,
            "User-Agent": MIYOUSHE_UA,
            "Content-Type": "application/json; charset=UTF-8",
            "x-rpc-client_type": "2",
            "x-rpc-app_version": BBS_VERSION,
            "x-rpc-sys_version": "12",
            "x-rpc-channel": "miyousheluodi",
            "x-rpc-device_id": self.device_id,
            "x-rpc-device_name": "Xiaomi MI 6",
            "x-rpc-device_model": "Mi 6",
            "Referer": "https://app.mihoyo.com",
            "DS": ds_v2(BBS_X6_SALT, body=body),
        }

    async def sign_in(self, client: httpx.AsyncClient, cookie: str) -> tuple[bool, str]:
        # 社区签到按板块签到，星布谷地板块 gid=10；请求体必须和 DS 里的 b 一致。
        body = f'{{"gids":"{GIDS}"}}'
        response = await client.post(
            SIGN_IN_URL,
            headers=self._bbs_headers(cookie, body),
            content=body.encode("utf-8"),
        )
        try:
            data = response.json()
        except ValueError:
            return False, "接口返回非 JSON"
        logger.info(
            "米游社签到响应(gid=%s)：%s",
            GIDS,
            json.dumps(data, ensure_ascii=False)[:600],
        )
        code = data.get("retcode")
        if code == 0:
            return True, "签到成功"
        message = str(data.get("message") or "签到失败")
        if code in (-5003, 1008) or "已签到" in message or "重复打卡" in message:
            return True, "今天已经签过了"
        if code == 1034:
            return False, "触发验证码，稍后再试"
        return False, f"{message}({code})"

    # ------------------------------------------------------------ 官方版区

    async def forum_posts(
        self,
        client: httpx.AsyncClient,
        page_size: int = 20,
    ) -> list[dict[str, Any]]:
        response = await client.get(
            f"{BBS_API}/post/wapi/getForumPostList",
            params={
                "forum_id": OFFICIAL_FORUM_ID,
                "is_good": "false",
                "is_hot": "false",
                "page_size": page_size,
                "sort_type": 1,
            },
            headers={"User-Agent": MIYOUSHE_UA, "Referer": "https://www.miyoushe.com/"},
        )
        data = response.json()
        if data.get("retcode") != 0:
            raise MiyousheError(str(data.get("message") or "帖子接口异常"))
        posts = []
        for row in (data.get("data") or {}).get("list") or []:
            post = row.get("post") or {}
            if not post.get("post_id"):
                continue
            posts.append(
                {
                    "id": str(post.get("post_id")),
                    "title": str(post.get("subject") or "").strip(),
                    "created_at": int(post.get("created_at") or 0),
                    "cover": str((row.get("image_list") or [{}])[0].get("url") or ""),
                    "content": str(post.get("content") or ""),
                },
            )
        return posts

    async def post_full(
        self,
        client: httpx.AsyncClient,
        post_id: str,
    ) -> dict[str, Any]:
        response = await client.get(
            f"{BBS_API}/post/wapi/getPostFull",
            params={"post_id": post_id, "read": 1},
            headers={"User-Agent": MIYOUSHE_UA, "Referer": "https://www.miyoushe.com/"},
        )
        data = response.json()
        if data.get("retcode") != 0:
            raise MiyousheError(str(data.get("message") or "帖子详情异常"))
        payload = data.get("data") or {}
        # 详情接口的结构是 data.post.post，外层还包着 forum / image_list 等。
        container = payload.get("post") if isinstance(payload.get("post"), dict) else {}
        post = container.get("post") if isinstance(container.get("post"), dict) else {}
        cover = container.get("cover") if isinstance(container.get("cover"), dict) else {}
        raw_images = container.get("image_list")
        images = raw_images if isinstance(raw_images, list) else []
        cover_url = str(cover.get("url") or "")
        if not cover_url and images:
            first = images[0] if isinstance(images[0], dict) else {}
            cover_url = str(first.get("url") or "")
        return {
            "id": str(post.get("post_id") or post_id),
            "title": str(post.get("subject") or "").strip(),
            "content": str(post.get("content") or ""),
            "created_at": int(post.get("created_at") or 0),
            "cover": cover_url,
        }

    # ------------------------------------------------------------ 官网资讯

    @classmethod
    def _planet_publish_time(cls, row: dict[str, Any]) -> int:
        """优先用生效时间（dtStartTime），没有或明显是占位值再用创建时间。"""

        # dtStartTime 是运营填写的北京时间，dtCreateTime 才是 UTC 系统时间。
        start = cls._parse_planet_local(row.get("dtStartTime"))
        created = cls._parse_planet_time(row.get("dtCreateTime"))
        limit = int(time.time()) + 90 * 86400
        if start and start <= limit:
            return start
        return created

    @staticmethod
    def _parse_planet_local(value: Any) -> int:
        """解析北京时间字符串（dtStartTime）。"""

        try:
            parsed = datetime.strptime(str(value), "%Y-%m-%d %H:%M:%S")
        except (TypeError, ValueError):
            return 0
        return int(parsed.replace(tzinfo=CHINA_TZ).timestamp())

    @staticmethod
    def _parse_planet_time(value: Any) -> int:
        # 官网接口返回的是 UTC 时间，页面展示时才 +8。
        try:
            parsed = datetime.strptime(str(value), "%Y-%m-%d %H:%M:%S")
        except (TypeError, ValueError):
            return 0
        return int(parsed.replace(tzinfo=UTC).timestamp())

    async def planet_news(
        self,
        client: httpx.AsyncClient,
        page_size: int = 10,
    ) -> list[dict[str, Any]]:
        response = await client.get(
            PLANET_CONTENT_URL,
            params={
                "isPreview": 0,
                "iChanId": 1262,
                "iPage": 1,
                "iPageSize": page_size,
                "sLangKey": "zh-cn",
            },
            headers={"User-Agent": MIYOUSHE_UA},
        )
        data = response.json()
        items = []
        for row in (data.get("data") or {}).get("list") or []:
            items.append(
                {
                    "id": f"planet-{row.get('iInfoId')}",
                    "title": str(row.get("sTitle") or "").strip(),
                    "content": str(row.get("sContent") or ""),
                    "created_at": self._planet_publish_time(row),
                    "cover": "",
                    "source": "官网",
                },
            )
        return items



