from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from app.common import normalize

ResourceId = Annotated[int, Field(gt=0, le=2**63 - 1)]


class StrictBody(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Start(StrictBody):
    mode: Literal["plan", "study", "quiz", "mistakes", "retry"]
    scope: Literal["all", "new", "review", "selected"] = "all"
    word_ids: list[ResourceId] | None = None
    count: int | None = Field(default=None, ge=1)
    from_session_id: ResourceId | None = None

    @model_validator(mode="after")
    def valid_scope(self) -> Self:
        if self.mode == "plan":
            if self.scope == "selected" or any(
                x is not None for x in (self.word_ids, self.count, self.from_session_id)
            ):
                raise ValueError("计划仅允许按计划范围选词")
        else:
            if self.scope not in ("all", "selected"):
                raise ValueError("自由练习范围无效")
            if self.mode == "retry" and not self.from_session_id:
                raise ValueError("请指定需要重练的练习")
            if self.scope == "selected" and not (self.word_ids or self.from_session_id):
                raise ValueError("请选择练习词条")
        return self


class Revision(StrictBody):
    revision: int = Field(ge=1)


class Event(StrictBody):
    event_id: UUID
    kind: Literal["view", "reveal", "active"]
    item_id: ResourceId
    started_at: AwareDatetime
    ended_at: AwareDatetime | None = None

    @model_validator(mode="after")
    def valid_interval(self) -> Self:
        if self.kind == "active" and not self.ended_at:
            raise ValueError("计时事件缺少结束时间")
        if self.ended_at and self.ended_at < self.started_at:
            raise ValueError("结束时间早于开始时间")
        return self


class Events(Revision):
    events: list[Event] = Field(min_length=1, max_length=500)


class ItemAction(Revision):
    item_id: ResourceId


class Answer(ItemAction):
    action: Literal["submit", "unknown"]
    answer: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def valid_answer(self) -> Self:
        if self.action == "unknown":
            if self.answer is not None:
                raise ValueError("选择不会时答案应为空")
        elif not self.answer or not normalize(self.answer) or "\x00" in self.answer:
            raise ValueError("请输入拼写，或选择不会")
        return self


class StateChange(Revision):
    action: Literal["pause", "resume", "end", "next_group"]
