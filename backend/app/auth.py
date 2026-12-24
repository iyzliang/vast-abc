import os
import secrets
from datetime import timedelta
from hashlib import sha256
from typing import Annotated

import httpx
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.common import ApiError, now
from app.db import Db
from app.models import AuthSession, Preferences, User

router = APIRouter(prefix="/auth", tags=["登录"])
DEV_LOGIN = os.getenv("APP_ENV") == "development" and os.getenv("ALLOW_DEV_LOGIN") == "1"


def token_digest(token: str) -> str:
    return sha256(token.encode()).hexdigest()


def current_user(request: Request) -> User:
    return request.state.user


CurrentUser = Annotated[User, Depends(current_user)]


def authenticate(db: Session, request: Request, lock: bool) -> User:
    kind, _, token = request.headers.get("authorization", "").partition(" ")
    if kind.lower() != "bearer" or not token:
        raise ApiError(401, "SESSION_EXPIRED", "请重新登录。")
    digest = token_digest(token)
    stmt = (
        select(User)
        .join(AuthSession)
        .where(AuthSession.token_digest == digest, AuthSession.expires_at > now())
    )
    if lock:
        stmt = stmt.with_for_update(of=User)
    user = db.scalar(stmt)
    if not user or (not DEV_LOGIN and user.wx_openid.startswith("dev:")):
        raise ApiError(401, "SESSION_EXPIRED", "登录已过期，请重新登录。")
    request.state.token_digest = digest
    version = request.headers.get("x-data-version")
    if version and version != str(user.data_version):
        raise ApiError(409, "DATA_VERSION_EXPIRED", "个人数据已重置，请刷新。")
    return user


class WechatCode(BaseModel):
    code: str = Field(min_length=1, max_length=500)


class DevIdentity(BaseModel):
    identity: str = Field(pattern="^[a-zA-Z0-9_-]{1,50}$")


def login(db: Session, openid: str) -> dict:
    user_id = db.scalar(
        insert(User)
        .values(wx_openid=openid, public_no=secrets.token_hex(6).upper())
        .on_conflict_do_nothing(index_elements=["wx_openid"])
        .returning(User.id)
    )
    if user_id is not None:
        db.add(Preferences(user_id=user_id))
    user = db.scalar(select(User).where(User.wx_openid == openid).with_for_update())
    token = secrets.token_urlsafe(32)
    expiry = now() + timedelta(days=14)
    db.add(AuthSession(token_digest=token_digest(token), user_id=user.id, expires_at=expiry))
    return {
        "token": token,
        "user_no": user.public_no,
        "expires_at": expiry,
        "is_new": user_id is not None,
        "data_version": user.data_version,
    }


@router.post("/wechat")
def wechat_login(body: WechatCode, db: Db):
    secret = os.getenv("WECHAT_APP_SECRET")
    if not secret:
        raise ApiError(503, "WECHAT_NOT_CONFIGURED", "服务端未配置微信登录。")
    try:
        response = httpx.get(
            "https://api.weixin.qq.com/sns/jscode2session",
            params={
                "appid": os.environ.get("WECHAT_APP_ID", "wxdd339c8186af23a7"),
                "secret": secret,
                "js_code": body.code,
                "grant_type": "authorization_code",
            },
            timeout=8,
        )
        response.raise_for_status()
        payload = response.json()
    except (httpx.HTTPError, ValueError):
        raise ApiError(503, "WECHAT_UNAVAILABLE", "微信登录暂时不可用，请稍后重试。") from None
    if not payload.get("openid"):
        raise ApiError(401, "WECHAT_LOGIN_FAILED", "微信登录失败，请重新获取登录凭证。")
    return login(db, payload["openid"])


if DEV_LOGIN:

    @router.post("/dev")
    def dev_login(body: DevIdentity, db: Db):
        return login(db, f"dev:{body.identity}")
