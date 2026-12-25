"""Interview profiles: one complaint, its possible conditions and the yes/no questions that separate them."""
from typing import Annotated

from fastapi import HTTPException
from pydantic import BaseModel, Field, model_validator

from decision import Label

# 0 and 1 are refused because one misread answer would then rule a condition in or out for good.
Rate = Annotated[float, Field(strict=True, gt=0, lt=1)]


class Condition(BaseModel, extra="forbid"):
    odds: Rate
    dangerous: bool = False


class Age(BaseModel, extra="forbid"):
    years: int = Field(ge=1, le=120)
    rates: dict[Label, Rate]


class Question(BaseModel, extra="forbid"):
    text: str = Field(min_length=1, max_length=300)
    rates: dict[Label, Rate]
    # An answer is only picked up from the first message if it has one of these words.
    needs: list[Label] | None = Field(default=None, min_length=1, max_length=32)


class InterviewProfile(BaseModel, extra="forbid"):
    complaint: Label
    terms: list[Label] = Field(min_length=1, max_length=24)
    conditions: dict[Label, Condition] = Field(min_length=2, max_length=8)
    at_least: Age
    questions: dict[Label, Question] = Field(min_length=1, max_length=64)
    ask: int = Field(ge=1, le=16)
    note: str = Field(min_length=1, max_length=500)

    @model_validator(mode="after")
    def check(self):
        if abs(sum(c.odds for c in self.conditions.values()) - 1) > .01:
            raise ValueError("Starting odds must add up to 1")
        if any(q.rates.keys() != self.conditions.keys() for q in (self.at_least, *self.questions.values())):
            raise ValueError("Give every question a rate for every condition")
        return self


def register(app, connect):
    @app.get("/workspaces/{workspace_id}/interview-profiles")
    def profiles(workspace_id: str):
        with connect() as db:
            rows = db.execute("""
                SELECT id,event->'data'->'content'->'interview_profile' FROM items
                WHERE workspace_id=%s AND status='selected' AND event->>'type'='constraint.v1'
                  AND event->'data'->'content' ? 'interview_profile'
                ORDER BY id LIMIT 9
            """, (workspace_id,)).fetchall()
        if len(rows) > 8:
            raise HTTPException(409, "Too many interview profiles")
        return [dict(id=key, profile=profile) for key, profile in rows]
