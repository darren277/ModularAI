"""Prospective forecasts and advisory reviews. Never invokes a reasoning strategy."""
from collections import defaultdict
from urllib.parse import urlencode
from urllib.request import urlopen
from uuid import UUID, NAMESPACE_URL, uuid5
import json

from fastapi import APIRouter, HTTPException
from psycopg.types.json import Jsonb

from registry import PROVIDERS

router = APIRouter()
STRATEGY = "information_gain.v1"


@router.get("/metacognition/taxonomy")
def taxonomy(concept: str | None = None):
    suffix = "?" + urlencode({"concept": concept}) if concept else ""
    try:
        with urlopen(PROVIDERS["ontological_memory"] + "/taxonomy" + suffix, timeout=5) as r:
            return json.load(r)
    except OSError:
        raise HTTPException(503, "Enable the ontology service to browse the taxonomy")


def forecast(ws, root, child_id, bid, remaining):
    """Commit before tool invocation. Retries preserve the first forecast."""
    from workspace import connect
    goal = UUID(root["id"])
    report = uuid5(goal, "investigation")
    attempt = uuid5(report, "attempt:" + bid["id"])
    reflection = uuid5(NAMESPACE_URL, f"modularai:ontology:v1:{ws}:{root['retry_id']}")
    belief = uuid5(NAMESPACE_URL, f"modularai:inference:v1:{ws}:{reflection}")
    snapshot = dict(strategy=bid.get("strategy", STRATEGY), task="obtain_calibration", effect=root["effect"],
                    cause=bid["cause"], provider=bid["provider"], offer=bid["id"],
                    hit_probability=bid["hit_probability"], cost=bid["cost"],
                    expected_bits=bid["gain"], budget_remaining=remaining,
                    previous_hits=bid["hits"], previous_misses=bid["misses"])
    with connect() as db:
        db.execute("""
            INSERT INTO meta_attempts(workspace_id,attempt_id,goal_id,child_id,report_id,
                                      fact_id,reflection_id,belief_id,forecast)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING
        """, (ws, attempt, goal, child_id, report, uuid5(report, bid["id"]),
              reflection, belief, Jsonb(snapshot)))
    return str(attempt)


def advice(review):
    if review["goal_status"] in ("paused", "cancelled"):
        return "respect_goal_state"
    if not review["hit"]:
        return "record_miss"
    if review["selection"] == "disagreement":
        return "request_independent_adjudication"
    if review["selection"] == "unconfirmed":
        return "seek_independent_verification"
    if review["retry_status"] == "conflict":
        return "request_independent_adjudication"
    if review["selection"] == "deferred":
        return "inspect_attention"
    if not review["attributed"]:
        return "check_competing_evidence"
    if review["retry_status"] == "belief_produced":
        return "seek_independent_verification"
    if review["retry_status"] == "blocked":
        return "review_model_assumptions"
    return "await_remaining_evidence_or_retry"


# Link via exact IDs, never by temporal proximity or a shared cause name.
JOIN = """
 FROM meta_attempts a
 JOIN goals g ON g.workspace_id=a.workspace_id AND g.goal_id=a.goal_id
 JOIN items root ON root.workspace_id=a.workspace_id AND root.id=g.revision_id
 JOIN goals c ON c.workspace_id=a.workspace_id AND c.goal_id=a.child_id
 JOIN items child ON child.workspace_id=a.workspace_id AND child.id=c.revision_id
 LEFT JOIN items fact ON fact.workspace_id=a.workspace_id AND fact.id=a.fact_id
 LEFT JOIN items r ON r.workspace_id=a.workspace_id AND r.id=a.reflection_id AND r.status='selected'
 LEFT JOIN items b ON b.workspace_id=a.workspace_id AND b.id=a.belief_id AND b.status='selected'
 LEFT JOIN items old ON old.workspace_id=a.workspace_id AND old.id=a.review_id
"""


def monitor(db, item):
    from workspace import Item, store
    ws = item.workspace_id
    if item.source == "metacognition":
        return
    if item.type == "goal.v1" and item.source == "goals":
        key = item.data.content.get("id")
        if not isinstance(key, str):
            return
        clause = "a.goal_id::text=%s"
    elif (item.type, item.source) in {("reflection.v1","acquisition"), ("fact.v1","acquisition"),
                                     ("reflection.v1","ontological_memory"), ("belief.v1","bayesian")}:
        key = item.id
        clause = "%s IN (a.report_id,a.fact_id,a.reflection_id,a.belief_id)"
    else:
        return
    rows = db.execute("""
        SELECT a.attempt_id,a.forecast,a.hit,a.goal_id,a.child_id,a.report_id,COALESCE(a.disposition,fact.status),
               root.event->'data'->'content'->>'status',child.event,r.event,b.event,
               old.event->'data'->'content',a.fact_id
    """ + JOIN + " WHERE a.workspace_id=%s AND a.hit IS NOT NULL AND " + clause +
        " FOR UPDATE OF a", (ws,key)).fetchall()
    for attempt, prediction, hit, goal, child, report, selection, status, leaf, reflection, belief, old, fact in rows:
        if hit and selection in (None, "pending"):
            continue
        evidence = leaf["data"]
        attributed = bool(hit and evidence["content"]["change"] == "evidence_received"
                          and str(fact) in evidence["derived_from"])
        retry = "waiting"
        model_status = None
        refs = [report]
        if hit and selection in ("selected", "deferred"):
            refs.append(fact)
        if attributed:
            refs.append(leaf["id"])
        if reflection:
            refs.append(reflection["id"])
            model = reflection["data"]["content"].get("noisy_or", {})
            model_status = model.get("status")
            retry = "pending" if model_status == "ready" else "blocked"
            if model.get("conflicts"):
                retry = "conflict"
            if belief and reflection["id"] in belief["data"]["derived_from"]:
                retry = "belief_produced"
                refs.append(belief["id"])
        review = dict(attempt_id=str(attempt), goal_id=str(goal), child_id=str(child),
                      forecast=prediction, hit=hit, selection=selection if hit else "no_record",
                      attributed=attributed, goal_status=status, retry_status=retry, model_status=model_status,
                      correctness="unknown", brier=(prediction["hit_probability"]-int(hit))**2,
                      concepts=["declarative.person", "procedural.strategy", "conditional.task",
                                "monitoring", "judgment", "self_regulation"])
        review["advice"] = advice(review)
        if old == review:
            continue
        review_id = uuid5(attempt, json.dumps(review, sort_keys=True))
        event = Item(id=review_id, workspace_id=ws, source="metacognition", type="reflection.v1",
                     data={"derived_from": refs, "content": review})
        store(db, event, publish=True)
        db.execute("UPDATE meta_attempts SET review_id=%s WHERE workspace_id=%s AND attempt_id=%s",
                   (review_id,ws,attempt))


@router.get("/workspaces/{workspace_id}/metacognition")
def self_model(workspace_id: str):
    from workspace import connect
    groups = defaultdict(list)
    attempts = []
    with connect() as db:
        rows = db.execute("""
            SELECT a.attempt_id,a.forecast_at,a.forecast,old.event,
                   root.event->'data'->'content'->>'status'
        """ + JOIN + " WHERE a.workspace_id=%s ORDER BY a.forecast_at DESC", (workspace_id,))
        for key, when, prediction, event, status in rows:
            attempts.append(dict(id=key, forecast_at=when, forecast=prediction,
                                 goal_status=status, review=event))
            if event:
                groups[prediction["strategy"], prediction["task"], prediction["provider"]].append(
                    event["data"]["content"])
    summaries = []
    for (strategy, task, provider), records in groups.items():
        n = len(records)
        hits = sum(r["hit"] for r in records)
        resolved = sum(r["attributed"] for r in records)
        spent = sum(r["forecast"]["cost"] for r in records)
        summaries.append(dict(strategy=strategy, task=task, provider=provider, attempts=n,
                              hits=hits, supported_completions=resolved, spent=spent,
                              completions_per_hit=resolved/hits if hits else None,
                              cost_per_completion=spent/resolved if resolved else None,
                              brier=sum(r["brier"] for r in records)/n, baseline_brier=0.25,
                              supported_beliefs=sum(r["attributed"] and r["retry_status"] == "belief_produced"
                                                    for r in records)))
    return {"mode": "advisory", "providers": summaries, "attempts": attempts,
            "unreviewed": sum(a["review"] is None for a in attempts)}
