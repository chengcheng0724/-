"""DingTalk OAuth2 SSO, Mock Directory, active-employment guard, and short-lived tokens (F04)."""

from __future__ import annotations

import base64
from collections import deque
from dataclasses import dataclass, asdict
import hashlib
import hmac
import json
import time
from typing import Any, Callable, Iterable

import httpx

from .config import GatewaySettings, TOPICS


@dataclass
class AuthUser:
    """Authenticated employee identity bound to real-time employment status."""

    user_id: str
    name: str
    departments: list[str]
    title: str
    is_active: bool = True
    is_admin: bool = False
    auth_source: str = "mock"

    def to_public_dict(self, aftersales_departments: Iterable[str] | None = None) -> dict[str, Any]:
        payload = asdict(self)
        payload["authorized_topics"] = get_authorized_topics(self, aftersales_departments=aftersales_departments)
        return payload


def get_authorized_topics(user: AuthUser, aftersales_departments: Iterable[str] | None = None) -> list[str]:
    """Compute the allowed knowledge tiers for an employee."""
    if not user.is_active:
        return []
    allowed: list[str] = ["general_policy"]
    aftersales = TOPICS["aftersales_tech"]
    aftersales_depts = set(aftersales_departments if aftersales_departments is not None else (aftersales.allowed_departments or ()))
    if user.is_admin or any(dept in aftersales_depts for dept in user.departments):
        allowed.append("aftersales_tech")
    return allowed


class TokenError(Exception):
    """Raised when a session token is malformed, forged, or expired."""


class TokenManager:
    """HMAC-SHA256 stateless short-lived token signer (TTL <= 300s per F04)."""

    def __init__(self, secret: str, ttl_seconds: int = 300) -> None:
        self._secret = secret.encode("utf-8")
        self._ttl_seconds = max(30, min(int(ttl_seconds), 300))

    @staticmethod
    def _b64encode(raw: bytes) -> str:
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")

    @staticmethod
    def _b64decode(raw: str) -> bytes:
        padding = "=" * (-len(raw) % 4)
        return base64.urlsafe_b64decode((raw + padding).encode("ascii"))

    def issue(self, user_id: str, now: float | None = None) -> tuple[str, int]:
        issued_at = int(now if now is not None else time.time())
        expires_at = issued_at + self._ttl_seconds
        payload = json.dumps({"sub": user_id, "iat": issued_at, "exp": expires_at}, separators=(",", ":")).encode("utf-8")
        encoded_payload = self._b64encode(payload)
        sig = hmac.new(self._secret, encoded_payload.encode("ascii"), hashlib.sha256).digest()
        return f"{encoded_payload}.{self._b64encode(sig)}", expires_at

    def verify(self, token: str, now: float | None = None) -> dict[str, Any]:
        if not token or "." not in token:
            raise TokenError("无效的访问令牌格式")
        encoded_payload, encoded_sig = token.split(".", 1)
        expected_sig = hmac.new(self._secret, encoded_payload.encode("ascii"), hashlib.sha256).digest()
        try:
            actual_sig = self._b64decode(encoded_sig)
        except Exception as exc:
            raise TokenError("访问令牌签名损坏") from exc
        if not hmac.compare_digest(actual_sig, expected_sig):
            raise TokenError("访问令牌签名校验失败")
        try:
            payload = json.loads(self._b64decode(encoded_payload).decode("utf-8"))
        except Exception as exc:
            raise TokenError("访问令牌载荷解析失败") from exc
        current = now if now is not None else time.time()
        if int(payload.get("exp", 0)) <= current:
            raise TokenError("短期访问令牌已过期（超过 5 分钟），请重新免登鉴权")
        if not payload.get("sub"):
            raise TokenError("访问令牌缺少员工标识")
        return payload


class MockDirectory:
    """In-memory Mock employee directory for F04 offline verification & live revocation tests."""

    def __init__(
        self,
        admin_user_ids: tuple[str, ...] = ("dev_admin",),
        admin_ids_provider: Callable[[], set[str]] | None = None,
    ) -> None:
        self._static_admins = set(admin_user_ids) | {"dev_admin"}
        self._admin_ids_provider = admin_ids_provider
        admins = self._admin_ids()
        self._users: dict[str, AuthUser] = {
            "emp_normal": AuthUser(
                user_id="emp_normal",
                name="李明",
                departments=["综合行政部"],
                title="行政专员（全员公开权限）",
                is_active=True,
                is_admin="emp_normal" in admins,
                auth_source="mock",
            ),
            "emp_aftersales": AuthUser(
                user_id="emp_aftersales",
                name="张工",
                departments=["售后维保部"],
                title="售后维保工程师（双档权限）",
                is_active=True,
                is_admin="emp_aftersales" in admins,
                auth_source="mock",
            ),
            "emp_resigned": AuthUser(
                user_id="emp_resigned",
                name="王强（已离职）",
                departments=["工程部"],
                title="原工程专员（已移出通讯录）",
                is_active=False,
                is_admin=False,
                auth_source="mock",
            ),
            "dev_admin": AuthUser(
                user_id="dev_admin",
                name="系统管理员",
                departments=["技术研发部"],
                title="系统管理员 · 开发者运维",
                is_active=True,
                is_admin="dev_admin" in admins,
                auth_source="mock",
            ),
        }

    def _admin_ids(self) -> set[str]:
        return set(self._admin_ids_provider()) if self._admin_ids_provider else set(self._static_admins)

    def list_users(self) -> list[AuthUser]:
        return [self._clone(u) for u in self._users.values()]

    def get_user(self, user_id: str) -> AuthUser | None:
        user = self._users.get(user_id)
        return self._clone(user) if user else None

    def set_active(self, user_id: str, is_active: bool) -> AuthUser | None:
        user = self._users.get(user_id)
        if user is None:
            return None
        user.is_active = is_active
        return self._clone(user)

    def search_users(self, query: str = "", limit: int = 20) -> tuple[list[dict[str, Any]], str]:
        term = query.strip().lower()
        matches: list[dict[str, Any]] = []
        for u in self.list_users():
            if not u.is_active:
                continue
            hay = " ".join([u.name, u.user_id, *u.departments]).lower()
            if term and term not in hay:
                continue
            matches.append({"user_id": u.user_id, "name": u.name, "departments": list(u.departments)})
            if len(matches) >= max(1, min(limit, 50)):
                break
        return matches, "当前为本地模拟通讯录"

    def _clone(self, user: AuthUser) -> AuthUser:
        return AuthUser(
            user_id=user.user_id,
            name=user.name,
            departments=list(user.departments),
            title=user.title,
            is_active=user.is_active,
            is_admin=user.user_id in self._admin_ids(),
            auth_source=user.auth_source,
        )


class DingTalkDirectory:
    """Production DingTalk OAuth2 & Contacts real-time verification adapter (F04)."""

    TOKEN_URL = "https://api.dingtalk.com/v1.0/oauth2/accessToken"
    USERINFO_URL = "https://oapi.dingtalk.com/topapi/v2/user/getuserinfo"
    USER_DETAIL_URL = "https://oapi.dingtalk.com/topapi/v2/user/get"
    DEPT_DETAIL_URL = "https://oapi.dingtalk.com/topapi/v2/department/get"
    DEPT_LISTSUBID_URL = "https://oapi.dingtalk.com/topapi/v2/department/listsubid"
    USER_LISTSIMPLE_URL = "https://oapi.dingtalk.com/topapi/user/listsimple"

    def __init__(
        self,
        settings: GatewaySettings,
        admin_ids_provider: Callable[[], set[str]] | None = None,
    ) -> None:
        self._settings = settings
        self._admin_ids_provider = admin_ids_provider
        self._cached_token: str = ""
        self._token_expires_at: float = 0.0
        self._dept_cache: dict[str, tuple[str, float]] = {}
        self._directory_cache: tuple[list[dict[str, Any]], float] = ([], 0.0)

    def _admin_ids(self) -> set[str]:
        if self._admin_ids_provider:
            return set(self._admin_ids_provider())
        return set(self._settings.admin_user_ids)

    @property
    def is_configured(self) -> bool:
        return bool(self._settings.dingtalk_app_key and self._settings.dingtalk_app_secret)

    async def _get_app_access_token(self, client: httpx.AsyncClient) -> str:
        now = time.monotonic()
        if self._cached_token and now < self._token_expires_at:
            return self._cached_token
        resp = await client.post(
            self.TOKEN_URL,
            json={
                "appKey": self._settings.dingtalk_app_key,
                "appSecret": self._settings.dingtalk_app_secret,
            },
            timeout=10.0,
        )
        resp.raise_for_status()
        data = resp.json()
        token = data.get("accessToken")
        if not token:
            raise RuntimeError(f"钉钉 accessToken 获取失败: {data}")
        expire_in = int(data.get("expireIn") or 7200)
        ttl = max(60, expire_in - 120)
        self._cached_token = str(token)
        self._token_expires_at = now + ttl
        return self._cached_token

    async def _resolve_department_names(
        self,
        dept_ids: list[Any],
        app_token: str,
        client: httpx.AsyncClient,
    ) -> list[str]:
        """Resolve DingTalk numeric department IDs to human department names with a 300s cache."""
        resolved: list[str] = []
        now = time.monotonic()
        for raw_id in dept_ids:
            key = str(raw_id)
            cached = self._dept_cache.get(key)
            if cached and now < cached[1]:
                resolved.append(cached[0])
                continue
            name = key
            try:
                resp = await client.post(
                    self.DEPT_DETAIL_URL,
                    params={"access_token": app_token},
                    json={"dept_id": int(raw_id) if str(raw_id).isdigit() else raw_id},
                    timeout=10.0,
                )
                resp.raise_for_status()
                payload = resp.json()
                if payload.get("errcode") == 0 and isinstance(payload.get("result"), dict):
                    dept_name = str(payload["result"].get("name") or "").strip()
                    if dept_name:
                        name = dept_name
                        self._dept_cache[key] = (name, now + 300.0)
            except Exception:
                name = key
            resolved.append(name)
        return resolved

    async def authenticate_auth_code(self, auth_code: str) -> AuthUser:
        if not self.is_configured:
            raise RuntimeError("尚未配置 DINGTALK_APP_KEY / DINGTALK_APP_SECRET")
        async with httpx.AsyncClient() as client:
            app_token = await self._get_app_access_token(client)
            info_resp = await client.post(
                self.USERINFO_URL,
                params={"access_token": app_token},
                json={"code": auth_code},
                timeout=10.0,
            )
            info_resp.raise_for_status()
            info_data = info_resp.json()
            if info_data.get("errcode") != 0:
                raise PermissionError(f"钉钉免登换取用户失败: {info_data.get('errmsg')}")
            userid = info_data["result"]["userid"]
            return await self.fetch_user_detail(userid, app_token=app_token, client=client)

    async def fetch_user_detail(
        self,
        user_id: str,
        app_token: str | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> AuthUser:
        if not self.is_configured:
            raise RuntimeError("尚未配置 DINGTALK_APP_KEY / DINGTALK_APP_SECRET")
        own_client = client is None
        http = client or httpx.AsyncClient()
        try:
            token = app_token or await self._get_app_access_token(http)
            resp = await http.post(
                self.USER_DETAIL_URL,
                params={"access_token": token},
                json={"userid": user_id},
                timeout=10.0,
            )
            resp.raise_for_status()
            data = resp.json()
            if data.get("errcode") != 0:
                return AuthUser(
                    user_id=user_id,
                    name="已移出通讯录",
                    departments=[],
                    title="离职或停权账号",
                    is_active=False,
                    is_admin=False,
                    auth_source="dingtalk",
                )
            res = data["result"]
            if res.get("dept_name_list"):
                depts = [str(d) for d in res["dept_name_list"]]
            elif res.get("dept_id_list"):
                depts = await self._resolve_department_names(list(res["dept_id_list"]), token, http)
            else:
                depts = []
            return AuthUser(
                user_id=str(res["userid"]),
                name=str(res.get("name", user_id)),
                departments=depts,
                title=str(res.get("title", "在职员工") or "在职员工"),
                is_active=bool(res.get("active", True)),
                is_admin=str(res["userid"]) in self._admin_ids(),
                auth_source="dingtalk",
            )
        finally:
            if own_client:
                await http.aclose()

    async def search_users(self, query: str = "", limit: int = 20) -> tuple[list[dict[str, Any]], str]:
        """Search active DingTalk users via department traversal with a 10-minute cache."""
        if not self.is_configured:
            return [], "钉钉应用凭证未配置，可直接填写员工 userid 添加"
        now = time.monotonic()
        cached_users, expires_at = self._directory_cache
        if not cached_users or now >= expires_at:
            try:
                cached_users = await self._load_directory_users()
                self._directory_cache = (cached_users, time.monotonic() + 600.0)
            except Exception:
                return [], "钉钉通讯录检索暂不可用，可直接输入员工 userid 添加"
        term = query.strip().lower()
        matches: list[dict[str, Any]] = []
        for item in cached_users:
            hay = " ".join([item["name"], item["user_id"], *item["departments"]]).lower()
            if term and term not in hay:
                continue
            matches.append(dict(item))
            if len(matches) >= max(1, min(limit, 50)):
                break
        return matches, f"已同步钉钉通讯录（共 {len(cached_users)} 人）"

    async def _load_directory_users(self) -> list[dict[str, Any]]:
        async with httpx.AsyncClient() as client:
            token = await self._get_app_access_token(client)
            dept_ids: list[int] = [1]
            seen_depts: set[int] = {1}
            queue: deque[int] = deque([1])
            while queue and len(dept_ids) < 120:
                current = queue.popleft()
                resp = await client.post(
                    self.DEPT_LISTSUBID_URL,
                    params={"access_token": token},
                    json={"dept_id": current},
                    timeout=8.0,
                )
                resp.raise_for_status()
                payload = resp.json()
                if payload.get("errcode") != 0:
                    if current == 1:
                        raise RuntimeError(str(payload.get("errmsg") or "listsubid failed"))
                    continue
                for sub_id in payload.get("result", {}).get("dept_id_list", []) or []:
                    did = int(sub_id)
                    if did not in seen_depts:
                        seen_depts.add(did)
                        dept_ids.append(did)
                        queue.append(did)

            dept_names: dict[int, str] = {}
            resolved_names = await self._resolve_department_names(dept_ids, token, client)
            for did, dname in zip(dept_ids, resolved_names):
                dept_names[did] = dname if dname != str(did) else ("全公司" if did == 1 else f"部门{did}")

            by_uid: dict[str, dict[str, Any]] = {}
            for did in dept_ids:
                cursor = 0
                for _ in range(20):
                    resp = await client.post(
                        self.USER_LISTSIMPLE_URL,
                        params={"access_token": token},
                        json={"dept_id": did, "cursor": cursor, "size": 100},
                        timeout=8.0,
                    )
                    resp.raise_for_status()
                    payload = resp.json()
                    if payload.get("errcode") != 0:
                        break
                    result = payload.get("result") or {}
                    for entry in result.get("list") or []:
                        uid = str(entry.get("userid") or "").strip()
                        name = str(entry.get("name") or uid).strip()
                        if not uid:
                            continue
                        rec = by_uid.setdefault(uid, {"user_id": uid, "name": name, "departments": []})
                        dlabel = dept_names.get(did, "")
                        if dlabel and dlabel not in rec["departments"] and (did != 1 or not rec["departments"]):
                            if did != 1 and "全公司" in rec["departments"]:
                                rec["departments"].remove("全公司")
                            rec["departments"].append(dlabel)
                    if not result.get("has_more"):
                        break
                    next_cursor = result.get("next_cursor")
                    if next_cursor is None or int(next_cursor) <= cursor:
                        break
                    cursor = int(next_cursor)
            return sorted(by_uid.values(), key=lambda x: (x["name"], x["user_id"]))
