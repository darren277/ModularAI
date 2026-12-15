"""Workspace-local registration and audit API for read-only evidence sources."""
from uuid import UUID
from typing import Annotated
from math import isclose

from fastapi import APIRouter, HTTPException
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field, model_validator

from composition import Parameters, Probability
from decision import Label, Amount
from executive import Regulation

router = APIRouter(prefix="/workspaces/{workspace_id}")


class Acquisition(BaseModel, extra="forbid"):
    budget: Amount
    regulation: Regulation | None = None
    # A source hit reveals a discrete calibration class, a miss reveals nothing.
    hypotheses: dict[Label, Annotated[list[Probability], Field(min_length=2, max_length=16)]] = Field(
        min_length=1, max_length=8)

    @model_validator(mode="after")
    def distributions(self):
        if any(not isclose(sum(ps), 1) for ps in self.hypotheses.values()):
            raise ValueError("Each hypothesis distribution must sum to one")
        return self


class Offer(BaseModel, extra="forbid"):
    id: UUID
    provider: Label
    effect: Label
    cause: Label
    cost: int = Field(strict=True, ge=1, le=1000000)
    calibration: Parameters | None

    @model_validator(mode="after")
    def distinct(self):
        if self.effect == self.cause:
            raise ValueError("Self-causal sources are unsupported")
        return self


@router.post("/sources")
def register(workspace_id: str, source: Offer):
    from workspace import connect
    import hierarchy
    obj = source.model_dump(mode="json")
    with connect() as db:
        hierarchy.serialize(db, workspace_id)
        prior = db.execute("SELECT offer FROM evidence_sources WHERE workspace_id=%s AND id=%s",
                           (workspace_id, source.id)).fetchone()
        if prior and prior[0] != obj:
            raise HTTPException(409, "Source IDs are immutable")
        if not prior:
            count = db.execute("""SELECT count(*) FROM evidence_sources
                                WHERE workspace_id=%s AND offer->>'effect'=%s""",
                               (workspace_id, source.effect)).fetchone()[0]
            if count >= 32:
                raise HTTPException(409, "32 offers per effect maximum")
            db.execute("INSERT INTO evidence_sources VALUES (%s,%s,%s)",
                       (workspace_id, source.id, Jsonb(obj)))
    obj.pop("calibration")
    return obj


@router.get("/sources")
def catalog(workspace_id: str):
    from workspace import connect
    with connect() as db:
        return [row[0] for row in db.execute("""
            SELECT offer-'calibration' FROM evidence_sources WHERE workspace_id=%s ORDER BY id
        """, (workspace_id,))]


@router.get("/investigations")
def history(workspace_id: str):
    from workspace import connect
    with connect() as db:
        return [row[0] for row in db.execute("""
            SELECT i.event FROM investigations a JOIN items i
            ON i.workspace_id=a.workspace_id AND i.id=a.report_id
            WHERE a.workspace_id=%s ORDER BY i.created_at DESC LIMIT 100
        """, (workspace_id,))]
