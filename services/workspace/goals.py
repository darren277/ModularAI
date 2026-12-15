"""Goal lifecycle and deterministic motivation for workspace observations."""
from datetime import datetime, timezone
from typing import Literal
from uuid import UUID, NAMESPACE_URL, uuid5

from fastapi import APIRouter, HTTPException
import re
from pydantic import AwareDatetime, BaseModel, Field

from decision import Label

router = APIRouter(prefix="/workspaces/{workspace_id}/goals")


class Success(BaseModel, extra="forbid"):
    cause: Label
    action: Label


class Goal(BaseModel, extra="forbid"):
    id: UUID
    title: Label
    effect: Label
    importance: float = Field(strict=True, ge=0, le=1)
    target: int = Field(default=1, strict=True, ge=1, le=1000000)
    deadline: AwareDatetime | None = None
    verified_success: Success | None = None


class Change(BaseModel, extra="forbid"):
    version: int = Field(strict=True, ge=1)
    operation: Literal["pause", "resume", "cancel", "advance", "reprioritize"]
    importance: float | None = Field(default=None, strict=True, ge=0, le=1)


def ranked(state, now):
    remaining = (state["target"] - state["progress"]) / state["target"]
    urgency = 0.0
    if state["deadline"]:
        seconds = (datetime.fromisoformat(state["deadline"]) - now).total_seconds()
        urgency = min(1.0, max(0.0, 1 - seconds / 86400))
    priority = state["importance"] * remaining * (0.75 + 0.25 * urgency)
    return {**state, "remaining_fraction": remaining, "urgency": urgency,
            "priority": priority if state["status"] == "active" else 0.0}


CURRENT = """
    SELECT i.event->'data'->'content' FROM goals g
    JOIN items i ON i.workspace_id=g.workspace_id AND i.id=g.revision_id
    WHERE g.workspace_id=%s
"""


def lock_goal(db, ws, key):
    db.execute("SELECT 1 FROM goals WHERE workspace_id=%s AND goal_id=%s FOR UPDATE", (ws, key))
    row = db.execute(CURRENT + " AND g.goal_id=%s", (ws, key)).fetchone()
    if not row:
        raise HTTPException(404, "Goal not found")
    return row[0]


def revision(ws, key, version):
    return uuid5(NAMESPACE_URL, f"modularai:goal:v1:{ws}:{key}:{version}")


def save(db, ws, state, reason, outcome=None):
    from workspace import Item, store, Conflict
    version = state["version"]
    key = state["id"]
    refs = [revision(ws, key, version-1)] if version > 1 else []
    if outcome:
        refs.append(outcome)
    event = Item(id=revision(ws, key, version), workspace_id=ws, source="goals",
                 type="goal.v1", data={"content": {**state, "change": reason},
                                       "derived_from": refs})
    try:
        store(db, event, publish=True)
    except Conflict:
        raise HTTPException(409, "Goal revision ID already in use")
    if version == 1:
        db.execute("""
            INSERT INTO goals(workspace_id,goal_id,revision_id,effect)
            VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING
        """, (ws, key, event.id, state["effect"]))
        return lock_goal(db, ws, key)
    db.execute("UPDATE goals SET revision_id=%s WHERE workspace_id=%s AND goal_id=%s",
               (event.id, ws, key))
    return event.data.content


def advance(state):
    state["progress"] += 1
    if state["progress"] == state["target"]:
        state["status"] = "completed"


@router.post("")
def create(workspace_id: str, goal: Goal):
    from workspace import connect
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,100}", workspace_id):
        raise HTTPException(422, "Invalid workspace ID")
    state = dict(goal.model_dump(mode="json"), version=1, progress=0, status="active")
    with connect() as db:
        return ranked(save(db, workspace_id, state, "create"), datetime.now(timezone.utc))


@router.get("")
def agenda(workspace_id: str):
    from workspace import connect
    now = datetime.now(timezone.utc)
    with connect() as db:
        rows = db.execute(CURRENT, (workspace_id,))
        return sorted((ranked(row[0], now) for row in rows),
                      key=lambda g: (-g["priority"], g["id"]))


@router.patch("/{goal_id}")
def change(workspace_id: str, goal_id: UUID, command: Change):
    from workspace import connect
    with connect() as db:
        state = lock_goal(db, workspace_id, goal_id)
        status = state["status"]
        op = command.operation
        if state["version"] != command.version or status in ("completed", "cancelled"):
            raise HTTPException(409, "Stale revision or closed goal")
        if (op == "reprioritize") != (command.importance is not None):
            raise HTTPException(422, "Only reprioritize requires importance")
        if op == "reprioritize":
            state["importance"] = command.importance
        elif op == "pause" and status == "active":
            state["status"] = "paused"
        elif op == "resume" and status == "paused":
            state["status"] = "active"
        elif op == "cancel":
            state["status"] = "cancelled"
        elif op == "advance" and status == "active" and not state["verified_success"]:
            advance(state)
        else:
            raise HTTPException(409, "Operation not permitted in this state or tracking mode")
        state["version"] += 1
        return ranked(save(db, workspace_id, state, op), datetime.now(timezone.utc))


def attention(db, item, base):
    if item.type != "observation.v1" or "explain" not in item.data.content:
        return None
    effect = item.data.content["explain"]["effect"]
    rows = db.execute(CURRENT + " AND g.effect=%s", (item.workspace_id, effect))
    now = datetime.now(timezone.utc)
    candidates = [ranked(row[0], now) for row in rows if row[0]["status"] == "active"]
    if not candidates:
        return None
    winner = min(candidates, key=lambda g: (-g["priority"], g["id"]))
    return {"base": base, "goal": winner, "boost": min(1-base, 0.3 * winner["priority"])}


def credit(db, ws, observation_id, report, cause):
    if report.verified_effective is not True:
        return
    row = db.execute("SELECT attention FROM items WHERE workspace_id=%s AND id=%s",
                     (ws, observation_id)).fetchone()
    if not row or not row[0]:
        return
    key = row[0]["goal"]["id"]
    state = lock_goal(db, ws, key)
    if state["status"] == "active" and state["verified_success"] == {
            "action": report.action, "cause": cause}:
        advance(state)
        state["version"] += 1
        save(db, ws, state, "verified_success", report.id)
