"""Trusted local language adapter. Never hold a transaction across model calls."""
from uuid import UUID

from fastapi import HTTPException
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from episodes import Report, record
from workspace import connect, Item, store, Conflict


class Outcome(BaseModel, extra="forbid"):
    plan_id: UUID
    report: Report


class Turn(BaseModel, extra="forbid"):
    question: dict
    revision: int = Field(ge=0)
    focus: dict
    result: dict
    outcome: Outcome | None = None


class Completion(BaseModel):
    result: dict


def latest(db, ws, conversation, lock=False):
    if lock:
        db.execute("SELECT pg_advisory_xact_lock(hashtext(%s),hashtext(%s))", (ws, conversation))
    row = db.execute("""
        SELECT revision, focus, CASE WHEN pending THEN request_id END
        FROM conversation_turns WHERE workspace_id=%s AND conversation_id=%s
        ORDER BY revision DESC LIMIT 1
    """, (ws, conversation)).fetchone()
    revision, focus, pending = row or (0, {}, None)
    return dict(revision=revision, focus=focus, pending=pending)


def lookup(db, ws, conversation, key):
    row = db.execute("""
        SELECT conversation_id, question, result, pending FROM conversation_turns
        WHERE workspace_id=%s AND request_id=%s
    """, (ws, key)).fetchone()
    if row:
        if row[0] != conversation:
            raise HTTPException(409, "Request belongs to another conversation")
        return dict(question=row[1], result=row[2], pending=row[3])


def register(app):
    root = "/workspaces/{workspace_id}/conversations/{conversation_id}"
    path = root + "/turns/{request_id}"

    @app.get(root)
    def state(workspace_id: str, conversation_id: str):
        with connect() as db:
            return latest(db, workspace_id, conversation_id)

    @app.get(path)
    def replay(workspace_id: str, conversation_id: str, request_id: UUID):
        with connect() as db:
            return lookup(db, workspace_id, conversation_id, request_id)

    @app.post(path)
    def commit(workspace_id: str, conversation_id: str, request_id: UUID, turn: Turn):
        ws, cid, key = workspace_id, conversation_id, request_id
        with connect() as db:
            state = latest(db, ws, cid, True)
            prior = lookup(db, ws, cid, key)
            if prior:
                if prior["question"] != turn.question:
                    raise HTTPException(409, "Changed request")
                return prior
            if state["revision"] != turn.revision or state["pending"]:
                raise HTTPException(409, "Conversation changed or busy")
            pending = turn.result.get("status") == "ready"
            inserted = db.execute("""
                INSERT INTO conversation_turns
                (workspace_id,conversation_id,request_id,revision,question,focus,result,pending)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING
            """, (ws, cid, key, turn.revision + 1, Jsonb(turn.question),
                  Jsonb(turn.focus), Jsonb(turn.result), pending)).rowcount
            if not inserted or db.execute(
                    "SELECT 1 FROM items WHERE workspace_id=%s AND id=%s", (ws, key)).fetchone():
                raise HTTPException(409, "Request ID already used")
            if turn.outcome:
                # The report and the turn that made it commit together or not at all.
                try:
                    record(db, ws, turn.outcome.plan_id, turn.outcome.report)
                except Conflict:
                    raise HTTPException(409, "Outcome ID already used")
            if pending:
                item = Item.model_validate(turn.result.get("observation"))
                if (item.workspace_id, item.id, item.type) != (ws, key, "observation.v1"):
                    raise HTTPException(422, "Observation mismatch")
                try:
                    store(db, item, publish=True)
                except Conflict:
                    raise HTTPException(409, "Observation conflict")
            return lookup(db, ws, cid, key)

    @app.post(path + "/complete")
    def complete(workspace_id: str, conversation_id: str, request_id: UUID, body: Completion):
        with connect() as db:
            db.execute("""
                UPDATE conversation_turns SET pending=false, result=%s,
                    focus=focus || %s::jsonb
                WHERE workspace_id=%s AND conversation_id=%s AND request_id=%s AND pending
            """, (Jsonb(body.result), Jsonb({"plan_id": body.result.get("plan_id")}),
                  workspace_id, conversation_id, request_id))
            row = lookup(db, workspace_id, conversation_id, request_id)
            if not row:
                raise HTTPException(404, "Unknown turn")
            return row["result"]

    @app.get("/workspaces/{workspace_id}/incident-history")
    def history(workspace_id: str, entity: str, effect: str, current: UUID | None = None):
        with connect() as db:
            rows = db.execute("""
                WITH matches AS (
                    SELECT p.id AS plan_id, a.id AS observation_id, o.outcome_id,
                        COALESCE(a.event #>> '{data,content,language,incident_id}',
                                 a.id::text) AS incident_id, p.created_at
                    FROM items p JOIN items a ON p.workspace_id=a.workspace_id
                      AND p.event #>> '{data,derived_from,1}'=a.id::text
                    LEFT JOIN episode_outcomes o ON o.workspace_id=p.workspace_id AND o.plan_id=p.id
                    WHERE p.workspace_id=%s AND p.status='selected' AND a.status='selected'
                      AND p.event->>'type'='plan.v1' AND p.event->>'source'='optimal'
                      AND a.event->>'type'='observation.v1'
                      AND a.event #>> '{data,content,entity}'=%s
                      AND p.event #>> '{data,content,effect}'=%s
                )
                SELECT incident_id, observation_id, plan_id, outcome_id,
                    (SELECT count(DISTINCT incident_id) FROM matches),
                    count(*) OVER (), count(outcome_id) OVER (),
                    (SELECT count(DISTINCT incident_id) FROM matches WHERE incident_id <> %s)
                FROM matches ORDER BY created_at DESC, plan_id LIMIT 20
            """, (workspace_id, entity, effect, str(current))).fetchall()
        incidents, plans, outcomes, others = rows[0][4:] if rows else (0, 0, 0, 0)
        return dict(incidents=incidents, other_incidents=others, plans=plans, reported_outcomes=outcomes,
                    records=[dict(incident_id=r[0], observation_id=r[1], plan_id=r[2],
                                  outcome_id=r[3]) for r in rows])
