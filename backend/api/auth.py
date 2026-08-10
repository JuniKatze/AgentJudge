"""Authentication, SSO and two-role account administration boundary."""

from __future__ import annotations

import asyncio
import base64
import os
import secrets
import time
from typing import Literal

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, ConfigDict, Field

from time_budget import LOGIN_MAX_FAILURES, LOGIN_WINDOW_S, OIDC_STATE_TTL_S, SESSION_TTL_S


class ContractModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class LoginRequest(ContractModel):
    username: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=1, max_length=4096)


class ProfileUpdate(ContractModel):
    username: str = Field(min_length=1, max_length=40)
    avatarDataUrl: str | None = Field(default=None, max_length=800_000)
    removeAvatar: bool = False


class PasswordUpdate(ContractModel):
    currentPassword: str = Field(min_length=1, max_length=4096)
    newPassword: str = Field(min_length=1, max_length=4096)
    confirmPassword: str = Field(min_length=1, max_length=4096)


class UserCreate(ContractModel):
    username: str = Field(min_length=1, max_length=40)
    password: str = Field(min_length=1, max_length=4096)
    role: Literal["admin", "auditor"] = "auditor"


class UserUpdate(ContractModel):
    active: bool


class PasswordReset(ContractModel):
    password: str = Field(min_length=1, max_length=4096)


# ── Response contracts (single source for frontend codegen) ─────────────────

class _Resp(BaseModel):
    model_config = ConfigDict(extra="allow")


class UserView(_Resp):
    username: str
    role: str
    hasAvatar: bool
    avatarVersion: str
    userId: int | None = None
    active: bool | None = None


class UserListView(_Resp):
    users: list[UserView]


class LoginResultView(_Resp):
    user: UserView
    sessionId: str
    expiresAt: str


class AuthStatusView(_Resp):
    initialized: bool
    authenticated: bool
    user: UserView | None = None


class SsoStatusView(_Resp):
    oidc: bool
    ldap: bool


class OkResult(_Resp):
    ok: bool = True


def _remote_addr(request: Request) -> str:
    return request.client.host if request.client else ""


def _decode_avatar(data_url: str) -> tuple[bytes, str]:
    if not data_url:
        raise ValueError("头像内容为空")
    try:
        header, encoded = data_url.split(",", 1)
        mime = header.removeprefix("data:").split(";", 1)[0].lower()
        if ";base64" not in header:
            raise ValueError
        data = base64.b64decode(encoded, validate=True)
    except Exception as exc:
        raise ValueError("头像数据格式无效") from exc
    if mime not in ("image/png", "image/jpeg", "image/webp"):
        raise ValueError("头像仅支持 PNG、JPEG 或 WebP")
    if not data or len(data) > 512 * 1024:
        raise ValueError("头像不能超过 512KB")
    return data, mime


class AuthBoundary:
    """Own session cookies, rate limits, SSO state and account routes."""

    session_cookie_name = "agentjudge_session"

    def __init__(self, state, logger) -> None:
        self._state = state
        self._log = logger
        self._login_failures: dict[str, list[float]] = {}
        self._oidc_states: dict[str, tuple[float, str]] = {}

    async def request_session(self, request: Request, touch: bool = True) -> dict | None:
        token = request.cookies.get(self.session_cookie_name, "")
        if not token or not hasattr(self._state, "auth_store"):
            return None
        return await self._state.auth_store.session(token, touch=touch)

    async def require_auth(self, request: Request) -> None:
        session = await self.request_session(request)
        if not session:
            raise HTTPException(status_code=401, detail="unauthorized")
        request.state.admin = session
        request.state.session_token = request.cookies.get(self.session_cookie_name, "")

    async def require_admin(self, request: Request) -> None:
        if (request.state.admin or {}).get("role") != "admin":
            raise HTTPException(status_code=403, detail="需要管理员权限")

    async def require_auditor(self, request: Request) -> None:
        if (request.state.admin or {}).get("role") not in ("admin", "auditor"):
            raise HTTPException(status_code=403, detail="需要审计权限")

    def _login_is_blocked(self, remote: str) -> bool:
        now = time.monotonic()
        recent = [
            attempt for attempt in self._login_failures.get(remote, [])
            if now - attempt < LOGIN_WINDOW_S
        ]
        self._login_failures[remote] = recent
        return len(recent) >= LOGIN_MAX_FAILURES

    def _record_login_failure(self, remote: str) -> None:
        self._login_failures.setdefault(remote, []).append(time.monotonic())

    def _set_session_cookie(self, response: Response, request: Request, token: str) -> None:
        secure = (
            request.url.scheme == "https"
            or os.environ.get("AGENTJUDGE_COOKIE_SECURE") == "1"
        )
        response.set_cookie(
            self.session_cookie_name, token, max_age=SESSION_TTL_S,
            httponly=True, secure=secure, samesite="strict", path="/",
        )

    def _clear_session_cookie(self, response: Response) -> None:
        response.delete_cookie(
            self.session_cookie_name, path="/", httponly=True, samesite="strict",
        )

    async def disconnect_session_viewers(
        self, session_id: str, *, close_code: int = 4001,
    ) -> None:
        getattr(self._state, "viewer_identities", {}).pop(session_id, None)
        viewers = list(
            getattr(self._state, "viewer_sessions", {}).pop(session_id, set())
        )
        for websocket in viewers:
            self._state.hub.discard(websocket)
            try:
                await websocket.close(code=close_code)
            except Exception as exc:
                self._log.debug("viewer close failed during session revocation: %r", exc)

    async def disconnect_user_viewers(
        self, user_id: int, *, exclude_session_id: str = "",
    ) -> None:
        identities = getattr(self._state, "viewer_identities", {})
        session_ids = [
            session_id for session_id, identity in list(identities.items())
            if int(identity.get("userId") or 0) == int(user_id)
            and session_id != exclude_session_id
        ]
        for session_id in session_ids:
            await self.disconnect_session_viewers(session_id, close_code=4000)

    async def _provision_sso_user(self, username: str, role: str) -> dict | None:
        store = self._state.auth_store
        namespaced = f"sso:{username}"[:40]
        user = await store.find_user(namespaced)
        if user is None:
            try:
                await store.create_user(namespaced, secrets.token_urlsafe(24), role)
            except ValueError:
                return None
            user = await store.find_user(namespaced)
        elif user.get("role") != role:
            try:
                await store.set_role(user["userId"], role)
            except ValueError:
                return None
            user = await store.find_user(namespaced)
        return user

    def register(self, app: FastAPI) -> None:
        public = APIRouter(prefix="/api/auth", tags=["Auth"])
        protected = APIRouter(
            prefix="/api", tags=["Auth"], dependencies=[Depends(self.require_auth)],
        )

        @public.get("/status", response_model=AuthStatusView)
        async def status(request: Request):
            session = await self.request_session(request)
            return {
                "initialized": await self._state.auth_store.is_initialized(),
                "authenticated": bool(session),
                "user": (
                    {key: value for key, value in session.items() if key != "tokenHash"}
                    if session else None
                ),
            }

        @public.post("/login", response_model=LoginResultView)
        async def login(body: LoginRequest, request: Request):
            remote = _remote_addr(request)
            if self._login_is_blocked(remote):
                raise HTTPException(status_code=429, detail="登录尝试过多，请稍后再试")
            if not await self._state.auth_store.is_initialized():
                raise HTTPException(
                    status_code=503,
                    detail="管理员尚未初始化，请在服务器执行 make admin-init",
                )
            user = await self._state.auth_store.authenticate(body.username, body.password)
            if not user:
                self._record_login_failure(remote)
                await self._state.auth_store.record_event(
                    "login_failed", username=body.username, remote_addr=remote,
                )
                raise HTTPException(status_code=401, detail="用户名或密码错误")
            self._login_failures.pop(remote, None)
            token, session = await self._state.auth_store.create_session(user["userId"])
            await self._state.auth_store.record_event(
                "login_succeeded", username=user["username"], remote_addr=remote,
                detail=session["sessionId"],
            )
            response = JSONResponse({"user": user, **session})
            self._set_session_cookie(response, request, token)
            return response

        @public.post("/logout", response_model=OkResult)
        async def logout(request: Request):
            token = request.cookies.get(self.session_cookie_name, "")
            session = (
                await self._state.auth_store.session(token, touch=False) if token else None
            )
            session_id = await self._state.auth_store.revoke(token) if token else ""
            if session_id:
                await self._state.auth_store.record_event(
                    "logout", username=(session or {}).get("username", ""),
                    remote_addr=_remote_addr(request), detail=session_id,
                )
                await self.disconnect_session_viewers(session_id, close_code=4000)
            response = JSONResponse({"ok": True})
            self._clear_session_cookie(response)
            return response

        @public.get("/sso-status", response_model=SsoStatusView)
        async def sso_status():
            from setting.sso import ldap_enabled, oidc_enabled
            return {"oidc": oidc_enabled(), "ldap": ldap_enabled()}

        @public.get("/oidc/authorize")
        async def oidc_authorize():
            from setting.sso import build_authorize_url, oidc_enabled
            if not oidc_enabled():
                raise HTTPException(status_code=404, detail="OIDC 未启用")
            state = secrets.token_urlsafe(24)
            nonce = secrets.token_urlsafe(24)
            url = await build_authorize_url(state, nonce)
            if not url:
                raise HTTPException(status_code=503, detail="无法解析 OIDC 配置")
            now = time.monotonic()
            self._oidc_states[state] = (now, nonce)
            for stale in [
                key for key, (created, _nonce) in self._oidc_states.items()
                if now - created > OIDC_STATE_TTL_S
            ]:
                self._oidc_states.pop(stale, None)
            while len(self._oidc_states) > 500:
                oldest = min(self._oidc_states, key=lambda key: self._oidc_states[key][0])
                self._oidc_states.pop(oldest, None)
            return RedirectResponse(url)

        @public.get("/oidc/callback")
        async def oidc_callback(request: Request, code: str = "", state: str = ""):
            from setting.sso import exchange_and_verify, oidc_role_for
            state_record = self._oidc_states.pop(state, None)
            if (
                state_record is None
                or time.monotonic() - state_record[0] > OIDC_STATE_TTL_S
            ):
                raise HTTPException(status_code=403, detail="OIDC 状态无效或过期")
            result = await exchange_and_verify(code, state, state, state_record[1])
            if result is None:
                raise HTTPException(status_code=403, detail="OIDC 校验失败")
            _, claims = result
            username = str(
                claims.get("preferred_username") or claims.get("email")
                or claims.get("sub")
            )[:40]
            user = await self._provision_sso_user(username, oidc_role_for(claims))
            if user is None or not user.get("active", True):
                raise HTTPException(status_code=403, detail="SSO 账户不可用")
            token, _session = await self._state.auth_store.create_session(user["userId"])
            response = RedirectResponse("/", status_code=303)
            self._set_session_cookie(response, request, token)
            return response

        @public.post("/ldap", response_model=LoginResultView)
        async def ldap_login(body: LoginRequest, request: Request):
            from setting.sso import authenticate_ldap
            remote = _remote_addr(request)
            if self._login_is_blocked(remote):
                raise HTTPException(status_code=429, detail="登录尝试过多，请稍后再试")
            result = await asyncio.to_thread(
                authenticate_ldap, body.username, body.password,
            )
            if result is None:
                self._record_login_failure(remote)
                raise HTTPException(status_code=401, detail="LDAP 认证失败")
            self._login_failures.pop(remote, None)
            user = await self._provision_sso_user(result["username"], result["role"])
            if user is None or not user.get("active", True):
                raise HTTPException(status_code=403, detail="SSO 账户不可用")
            token, session = await self._state.auth_store.create_session(user["userId"])
            response = JSONResponse({"user": user, **session})
            self._set_session_cookie(response, request, token)
            return response

        @protected.get("/auth/me", response_model=UserView)
        async def me(request: Request):
            return {
                key: value for key, value in request.state.admin.items()
                if key != "tokenHash"
            }

        @protected.put("/auth/profile", response_model=UserView)
        async def update_profile(body: ProfileUpdate, request: Request):
            avatar_data = None
            avatar_mime = ""
            if body.avatarDataUrl:
                try:
                    avatar_data, avatar_mime = _decode_avatar(body.avatarDataUrl)
                except ValueError as exc:
                    raise HTTPException(status_code=400, detail=str(exc)) from exc
            try:
                user = await self._state.auth_store.update_profile(
                    request.state.admin["userId"], body.username,
                    avatar_data, avatar_mime, remove_avatar=body.removeAvatar,
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            await self._state.auth_store.record_event(
                "profile_updated", username=user["username"],
                remote_addr=_remote_addr(request),
            )
            return user

        @protected.put("/auth/password", response_model=OkResult)
        async def change_password(body: PasswordUpdate, request: Request):
            if body.newPassword != body.confirmPassword:
                raise HTTPException(status_code=400, detail="两次输入的新密码不一致")
            try:
                changed = await self._state.auth_store.change_password(
                    request.state.session_token, body.currentPassword, body.newPassword,
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            if not changed:
                raise HTTPException(status_code=400, detail="当前密码错误")
            await self.disconnect_user_viewers(
                int(request.state.admin["userId"]),
                exclude_session_id=request.state.admin["sessionId"],
            )
            await self._state.auth_store.record_event(
                "password_changed", username=request.state.admin["username"],
                remote_addr=_remote_addr(request),
            )
            return {"ok": True}

        @protected.get("/auth/avatar")
        async def avatar(request: Request):
            result = await self._state.auth_store.avatar(request.state.admin["userId"])
            if result is None:
                raise HTTPException(status_code=404, detail="avatar not set")
            data, mime, version = result
            return Response(
                content=data, media_type=mime,
                headers={"Cache-Control": "private, max-age=3600", "ETag": f'"{version}"'},
            )

        @protected.get("/users", dependencies=[Depends(self.require_admin)],
                       response_model=UserListView)
        async def list_users():
            return {"users": await self._state.auth_store.list_users()}

        @protected.post(
            "/users", status_code=201, dependencies=[Depends(self.require_admin)],
            response_model=UserView,
        )
        async def create_user(body: UserCreate, request: Request):
            try:
                user = await self._state.auth_store.create_user(
                    body.username, body.password, body.role,
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            if user is None:
                raise HTTPException(status_code=409, detail="用户名已存在")
            await self._state.auth_store.record_event(
                "user_created", username=user["username"],
                remote_addr=_remote_addr(request),
                detail=f"by {request.state.admin['username']}",
            )
            return user

        @protected.patch(
            "/users/{user_id}", dependencies=[Depends(self.require_admin)],
            response_model=UserView,
        )
        async def update_user(user_id: int, body: UserUpdate):
            try:
                found = await self._state.auth_store.set_active(user_id, body.active)
            except ValueError as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            if not found:
                raise HTTPException(status_code=404, detail="User not found")
            if not body.active:
                await self.disconnect_user_viewers(user_id)
            users = await self._state.auth_store.list_users()
            return next(user for user in users if int(user["userId"]) == user_id)

        @protected.post(
            "/users/{user_id}/reset-password",
            dependencies=[Depends(self.require_admin)], response_model=OkResult,
        )
        async def reset_password(user_id: int, body: PasswordReset, request: Request):
            try:
                found = await self._state.auth_store.reset_password(user_id, body.password)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            if not found:
                raise HTTPException(status_code=404, detail="User not found")
            await self.disconnect_user_viewers(user_id)
            await self._state.auth_store.record_event(
                "password_reset", username=f"user#{user_id}",
                remote_addr=_remote_addr(request),
                detail=f"by {request.state.admin['username']}",
            )
            return {"ok": True}

        app.include_router(public)
        app.include_router(protected)
