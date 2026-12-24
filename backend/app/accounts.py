from typing import Literal

from fastapi import APIRouter, Header, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, update
from sqlalchemy.orm import Session

from app.auth import CurrentUser
from app.common import ApiError
from app.db import Db
from app.jobs.access import ai_info, queue_clear
from app.jobs.files import remove_files
from app.jobs.models import AIDaily, Job
from app.learning.models import PracticeSession
from app.models import AuthSession, Operation, User, Word

router = APIRouter(prefix="/me", tags=["账号"])


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)
    daily_new: int = Field(20, ge=0, le=100)
    group_size: Literal[5, 10, 15, 20] = 5
    review_limit: Literal[20, 50, 100] | None = 50
    new_order: Literal["random", "oldest", "newest"] = "random"
    reinforce: bool = True
    show_note: bool = True
    show_example: bool = True


class ClearConfirmation(BaseModel):
    confirm: Literal["clear_learning_data"]


@router.get("")
def profile(user: CurrentUser, db: Db):
    return {
        "user_no": user.public_no,
        "data_version": user.data_version,
        "preferences": Settings.model_validate(user.preferences),
        "ai": ai_info(db, user.id),
        "features": {"audio_enabled": False},
    }


@router.put("/preferences")
@router.patch("/preferences")
def preferences(body: Settings, user: CurrentUser):
    for key, value in body.model_dump(exclude_unset=True).items():
        setattr(user.preferences, key, value)
    return Settings.model_validate(user.preferences)


@router.post("/clear", status_code=202)
def clear(body: ClearConfirmation, request: Request, user: CurrentUser, db: Db):
    user.state = "clearing"
    user.data_version += 1
    db.execute(
        delete(AuthSession).where(
            AuthSession.user_id == user.id, AuthSession.token_digest != request.state.token_digest
        )
    )
    return {**queue_clear(db, user.id), "data_version": user.data_version}


def clear_learning(db: Session, user_id: int):
    db.execute(delete(Job).where(Job.user_id == user_id, Job.kind != "clear"))
    db.execute(delete(PracticeSession).where(PracticeSession.user_id == user_id))
    db.execute(delete(Word).where(Word.user_id == user_id))
    db.execute(
        delete(Operation).where(
            Operation.user_id == user_id, Operation.action != "POST /api/v1/me/clear"
        )
    )
    db.execute(update(AIDaily).where(AIDaily.user_id == user_id).values(reserved=0))
    db.get(User, user_id).state = "active"
    remove_files(user_id)


@router.delete("", status_code=204)
def deactivate(user: CurrentUser, db: Db, x_confirm_action: str = Header("")):
    if x_confirm_action != "deactivate":
        raise ApiError(422, "CONFIRM_REQUIRED", "请确认注销账号。")
    db.execute(delete(User).where(User.id == user.id))
    remove_files(user.id)
    return Response(status_code=204)
