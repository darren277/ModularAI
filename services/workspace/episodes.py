"""Durable outcome reports and retrieval of the original decision trace."""
from uuid import UUID, NAMESPACE_URL, uuid5

from fastapi import HTTPException, Query
from pydantic import BaseModel, Field, StrictBool

from goals import credit
from decision import Label
from workspace import Item, Conflict, connect, store


class Report(BaseModel, extra="forbid"):
    id: UUID
    source: Label
    action: Label | None
    actual_net: float | None = Field(default=None, strict=True, ge=-1e10, le=1e10)
    verified_effective: StrictBool | None = None
    notes: str = Field(default="", max_length=2000)


def record(db, ws, key, report):
    row = db.execute("""
        SELECT event FROM items WHERE workspace_id=%s AND id=%s AND status='selected'
        AND event->>'type'='plan.v1' AND event->>'source'='optimal' FOR UPDATE
    """, (ws, key)).fetchone()
    if not row:
        raise HTTPException(404, "Selected plan not found")
    plan = row[0]["data"]
    refs = plan["derived_from"]
    if len(refs) != 2 or key != uuid5(NAMESPACE_URL, f"modularai:decision:v1:{ws}:{refs[0]}"):
        raise HTTPException(422, "Expected a generated decision plan")
    prior = db.execute("""
        SELECT i.event FROM episode_outcomes o JOIN items i
          ON i.workspace_id=o.workspace_id AND i.id=o.outcome_id
        WHERE o.workspace_id=%s AND o.plan_id=%s
    """, (ws, key)).fetchone()
    payload = report.model_dump(mode="json")
    if prior:
        if prior[0]["data"]["content"]["report"] != payload:
            raise HTTPException(409, "Episode already closed")
        return prior[0]

    decision = plan["content"]["decision"]
    options = {a["name"]: a for a in decision.get("options", [])}
    option = options.get(report.action)
    if report.action is not None and not option:
        raise HTTPException(422, "Report an evaluated action or null for deferral")
    observation = db.execute("""
        SELECT event->'data'->'content' FROM items WHERE workspace_id=%s AND id=%s
        AND event->>'type'='observation.v1' AND status='selected'
    """, (ws, refs[1])).fetchone()
    if not observation:
        raise HTTPException(422, "Missing observation")
    learning = observation[0].get("simulation", observation[0]).get("learning")
    if report.verified_effective is not None and not (option and learning):
        raise HTTPException(422, "A verified trial needs an executed action and opt-in learning")

    expected = option["expected_net"] if option else 0
    comparison = {"report": payload, "recommended": decision.get("recommendation"),
                  "expected_net": expected, "net_error": None if report.actual_net is None else report.actual_net - expected,
                  "eligible": report.verified_effective is not None}
    event = Item(id=report.id, workspace_id=ws, source=report.source, type="outcome.v1",
                 data={"derived_from": [key], "content": comparison})
    store(db, event, publish=True)
    inserted = db.execute("""
        INSERT INTO episode_outcomes
        (workspace_id,plan_id,outcome_id,cohort,effect,cause,action,effective)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING
    """, (ws, key, report.id, learning["cohort"] if learning else None,
          plan["content"]["effect"], option["cause"] if option else None,
          report.action, report.verified_effective)).rowcount
    if not inserted:
        raise Conflict()
    credit(db, ws, refs[1], report, option["cause"] if option else None)
    return event.model_dump(mode="json")


def register(app):
    root = "/workspaces/{workspace_id}/episodes"

    @app.post(root + "/{plan_id}/outcome")
    def close_episode(workspace_id: str, plan_id: UUID, report: Report):
        try:
            with connect() as db:
                return record(db, workspace_id, plan_id, report)
        except Conflict:
            raise HTTPException(409, "Outcome ID already used")

    @app.get(root)
    def episodes(workspace_id: str, limit: int = Query(50, ge=1, le=200)):
        with connect() as db:
            rows = db.execute("""
                SELECT p.id,p.created_at,p.event->'data'->'content'->'decision'->>'recommendation',
                       o.recorded_at,i.event->'data'->'content'
                FROM items p LEFT JOIN episode_outcomes o
                  ON p.workspace_id=o.workspace_id AND p.id=o.plan_id
                LEFT JOIN items i ON i.workspace_id=o.workspace_id AND i.id=o.outcome_id
                WHERE p.workspace_id=%s AND p.event->>'type'='plan.v1'
                  AND p.event->>'source'='optimal' AND p.status='selected'
                ORDER BY p.created_at DESC,p.id LIMIT %s
            """, (workspace_id, limit))
            return [dict(plan_id=k, created_at=t, recommended=a, closed_at=c, outcome=o)
                    for k,t,a,c,o in rows]

    @app.get(root + "/{plan_id}")
    def trace(workspace_id: str, plan_id: UUID):
        with connect() as db:
            rows = db.execute("""
                WITH RECURSIVE lineage(id) AS (
                    SELECT id FROM items WHERE workspace_id=%s AND id=%s AND status='selected'
                      AND event->>'type'='plan.v1' AND event->>'source'='optimal'
                    UNION
                    SELECT ref::uuid FROM lineage l JOIN items p ON p.id=l.id AND p.workspace_id=%s
                    CROSS JOIN LATERAL jsonb_array_elements_text(p.event->'data'->'derived_from') ref
                )
                SELECT created_at,event,attention FROM items WHERE workspace_id=%s AND id IN (
                    SELECT id FROM lineage UNION SELECT outcome_id FROM episode_outcomes
                    WHERE workspace_id=%s AND plan_id=%s
                ) ORDER BY created_at,id
            """, (workspace_id, plan_id, workspace_id, workspace_id, workspace_id, plan_id))
            events = [dict(created_at=t, event=e, attention=a) for t,e,a in rows]
            if not events:
                raise HTTPException(404, "Selected plan not found")
            return events
