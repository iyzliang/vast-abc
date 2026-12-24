import json
import logging
import re
from datetime import timedelta
from hashlib import sha256
from uuid import UUID, uuid4

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException

from app import accounts, auth, jobs, learning, words
from app.common import ApiError, now
from app.db import Db, SessionLocal
from app.models import Operation

app = FastAPI(title="Vast ABC", version="0.1.0", redirect_slashes=False)
prefix = "/api/v1"
for group in (auth, accounts, words, learning, jobs):
    app.include_router(group.router, prefix=prefix)
log = logging.getLogger("vast")


@app.get("/health", include_in_schema=False)
def health(db: Db):
    db.execute(text("SELECT 1 FROM alembic_version"))
    return {"status": "ok"}


@app.exception_handler(ApiError)
async def api_error(request: Request, error: ApiError):
    return JSONResponse(
        {
            "code": error.code,
            "message": error.message,
            "details": jsonable_encoder(error.details),
            "request_id": request.state.request_id,
        },
        status_code=error.status,
    )


@app.exception_handler(RequestValidationError)
async def invalid(request: Request, error: RequestValidationError):
    fields = [".".join(map(str, e["loc"])) for e in error.errors()]
    return await api_error(
        request, ApiError(422, "INVALID_INPUT", "请检查输入内容。", {"fields": fields})
    )


async def body_digest(request: Request) -> str:
    if int(request.headers.get("content-length") or 0) > 6 * 1024 * 1024:
        raise ApiError(413, "FILE_TOO_LARGE", "请拆分文件或减少提交内容。")
    raw = await request.body()
    if len(raw) > 6 * 1024 * 1024:
        raise ApiError(413, "FILE_TOO_LARGE", "请拆分文件或减少提交内容。")
    if request.headers.get("content-type", "").startswith("multipart/form-data"):
        # 文件重传时客户端可更换 multipart 边界，只比较文件内容。
        try:
            async with request.form(max_files=1) as form:
                upload = form.get("file")
                if upload is None or isinstance(upload, str):
                    raise ApiError(422, "INVALID_INPUT", "请选择 Excel 文件。")
                raw = await upload.read()
        except StarletteHTTPException as exc:
            raise ApiError(422, "INVALID_INPUT", "请上传一个有效的 Excel 文件。") from exc
    elif raw:
        try:
            raw = json.dumps(json.loads(raw), sort_keys=True).encode()
        except (UnicodeDecodeError, ValueError):
            raise ApiError(422, "INVALID_INPUT", "请提交有效的 JSON。") from None
    return sha256(raw).hexdigest()


def begin_request(request: Request, key: UUID | None, digest: str):
    db = request.state.db
    path = request.url.path
    request.state.user = user = auth.authenticate(
        db, request, lock=bool(key) or path.startswith((prefix + "/plans/", prefix + "/sessions/"))
    )
    if user.state != "active" and not (
        request.method == "GET" and re.fullmatch(r"/api/v1/jobs/\d+", path)
    ):
        raise ApiError(409, "ACCOUNT_BUSY", "正在清理数据，请稍后重试。")
    if key is None:
        return None
    action = f"{request.method} {path}"
    prior = db.get(Operation, (user.id, key))
    if prior:
        if prior.action != action or prior.body_digest != digest:
            raise ApiError(409, "IDEMPOTENCY_CONFLICT", "该请求标识已用于其他操作。")
        return JSONResponse(prior.response, status_code=prior.status)
    if request.method != "DELETE":
        request.state.receipt = Operation(
            user_id=user.id,
            key=key,
            action=action,
            body_digest=digest,
            expires_at=now() + timedelta(days=7),
        )
    return None


@app.middleware("http")
async def request_scope(request: Request, call_next):
    """业务修改和请求回执一起提交。提交成功后才把结果发给小程序。"""
    request.state.request_id = uuid4().hex
    request.state.db = db = SessionLocal()
    try:
        path = request.url.path
        if path.startswith(prefix + "/") and not path.startswith(prefix + "/auth/"):
            key = None
            digest = ""
            if request.method not in ("GET", "HEAD", "OPTIONS"):
                try:
                    key = UUID(request.headers.get("idempotency-key", ""))
                except ValueError:
                    raise ApiError(422, "INVALID_INPUT", "需要有效的 Idempotency-Key。") from None
                digest = await body_digest(request)
            replay = await run_in_threadpool(begin_request, request, key, digest)
            if replay:
                return replay
        response = await call_next(request)
        if 200 <= response.status_code < 300:
            receipt = getattr(request.state, "receipt", None)
            if receipt is not None:
                data = b"".join([part async for part in response.body_iterator])
                receipt.response = json.loads(data)
                receipt.status = response.status_code
                db.add(receipt)
                response = Response(
                    content=data, status_code=response.status_code, headers=dict(response.headers)
                )
            await run_in_threadpool(db.commit)
        response.headers["X-Request-Id"] = request.state.request_id
        return response
    except ApiError as error:
        return await api_error(request, error)
    except IntegrityError:
        return await api_error(request, ApiError(409, "VERSION_CONFLICT", "数据已更改，请刷新。"))
    except SQLAlchemyError as error:
        log.error(
            "database error request=%s type=%s", request.state.request_id, type(error).__name__
        )
        return await api_error(request, ApiError(503, "DB_UNAVAILABLE", "数据库暂时不可用。"))
    finally:
        await run_in_threadpool(db.close)
