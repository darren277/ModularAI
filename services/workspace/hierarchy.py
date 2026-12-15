"""Goal trees. All tree-changing transactions serialize within a workspace."""
from uuid import UUID, NAMESPACE_URL, uuid5

from fastapi import HTTPException

import goals


def serialize(db, ws):
    db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (ws,))


def split(db, ws, key, body):
    serialize(db, ws)
    parent = goals.lock_goal(db, ws, key)
    if (parent["version"] != body.version or parent["status"] != "active"
            or parent["progress"] or parent["verified_success"] or parent.get("children")
            or parent.get("kind") or parent.get("depth", 0) >= 5):
        raise HTTPException(409, "Expected an unstarted active manual leaf below depth five")
    ids = [child.id for child in body.children]
    if len(set(ids)) != len(ids) or db.execute(
            "SELECT 1 FROM goals WHERE workspace_id=%s AND goal_id=ANY(%s)", (ws, ids)).fetchone():
        raise HTTPException(409, "Children require distinct new goal IDs")
    parent.update(children=[str(k) for k in ids], target=len(ids), version=body.version+1)
    parent = goals.save(db, ws, parent, "decompose")
    for goal in body.children:
        child = dict(goal.model_dump(mode="json"), parent_id=str(key),
                     depth=parent.get("depth", 0)+1, version=1, progress=0, status="active")
        goals.save(db, ws, child, "subgoal", goals.revision(ws, key, parent["version"]))
    return parent


def roll_up(db, ws, child):
    while child["status"] == "completed" and child.get("parent_id"):
        parent = goals.lock_goal(db, ws, child["parent_id"])
        if parent["status"] != "active":
            raise RuntimeError("Inactive parent of a newly completed child")
        goals.advance(parent)
        parent["version"] += 1
        child = goals.save(db, ws, parent, "child_completed", goals.revision(ws, child["id"], child["version"]))
    if child.get("kind") == "acquire_evidence" and child["status"] == "completed":
        retry(db, ws, child)


def cascade(db, ws, parent, op):
    for key in parent.get("children", []):
        child = goals.lock_goal(db, ws, key)
        if child["status"] in ("completed", "cancelled"):
            continue
        child["status"] = parent["status"]
        child["version"] += 1
        goals.save(db, ws, child, "parent_" + op, goals.revision(ws, parent["id"], parent["version"]))
        cascade(db, ws, child, op)


def tree(db, ws, key):
    states = {s["id"]: s for s, in db.execute(goals.CURRENT, (ws,))}
    if str(key) not in states:
        raise HTTPException(404, "Goal not found")

    def branch(state):
        return {**state, "subgoals": [branch(states[k]) for k in state.get("children", [])]}
    return branch(states[str(key)])


def edge(content):
    triple = content.get("triple")
    if not triple or "noisy_or" not in content:
        return None
    if triple["predicate"] == "causes":
        return triple["object"], triple["subject"]
    if triple["predicate"] == "caused_by":
        return triple["subject"], triple["object"]


def retry(db, ws, root):
    from workspace import Item, store
    original = db.execute("SELECT event FROM items WHERE workspace_id=%s AND id=%s",
                          (ws, root["observation_id"])).fetchone()[0]
    # A new immutable observation re-enters the normal pipeline exactly once.
    replay = Item.model_validate(original)
    replay.id = UUID(root["retry_id"])
    replay.source = "goals.retry"
    replay.data.derived_from = [UUID(root["observation_id"]),
                                goals.revision(ws, root["id"], root["version"])]
    replay.data.relevance = max(0.5, replay.data.relevance)
    replay.data.salience = max(0.5, replay.data.salience)
    store(db, replay, publish=True)


def reconcile(db, ws, root):
    """Also handles facts arriving during lookup or while the parent was paused."""
    if root["status"] != "active":
        return
    rows = db.execute("""
        SELECT id,event->'data'->'content' FROM items WHERE workspace_id=%s
        AND status='selected' AND event->>'type'='fact.v1'
        AND event->'data'->'content' ? 'triple' ORDER BY created_at,id LIMIT 65
    """, (ws,)).fetchall()
    if len(rows) > 64:
        return
    evidence = {}
    for key, content in rows:
        pair = edge(content)
        if pair and pair[0] == root["effect"] and pair[1] != pair[0]:
            p = content["noisy_or"]
            evidence.setdefault(pair[1], {})[(p["prior"], p["strength"])] = key
    if any(len(values) > 1 for values in evidence.values()):
        return
    for key in root["children"]:
        leaf = goals.lock_goal(db, ws, key)
        if leaf["status"] != "active":
            continue
        cause = leaf["cause"] or next(iter(evidence), None)
        if cause in evidence:
            goals.advance(leaf)
            leaf["version"] += 1
            updated = goals.save(db, ws, leaf, "evidence_received", next(iter(evidence[cause].values())))
            roll_up(db, ws, updated)


def generate(db, item):
    """Translate a selected, attributable knowledge gap into required evidence."""
    ws = item.workspace_id
    route = item.data.content.get("routing")
    if isinstance(route, dict) and route.get("selected") == "stop":
        return
    plan = item.data.content.get("noisy_or")
    if not isinstance(plan, dict) or not item.data.derived_from:
        return
    obs = item.data.derived_from[0]
    if item.id != uuid5(NAMESPACE_URL, f"modularai:ontology:v1:{ws}:{obs}"):
        return
    if plan.get("status") == "unknown":
        causes = [None]
    elif plan.get("status") == "needs_parameters" and not plan.get("conflicts"):
        causes = plan.get("missing")
        if not isinstance(causes, list) or not 1 <= len(causes) <= 8 or not all(
                isinstance(c, str) and 0 < len(c) <= 200 for c in causes):
            return
        causes = sorted(set(causes))
    else:
        return
    original = db.execute("""
        SELECT event FROM items WHERE workspace_id=%s AND id=%s AND status='selected'
        AND event->>'type'='observation.v1'
    """, (ws, obs)).fetchone()
    if not original or original[0]["source"] == "goals.retry":
        return
    effect = original[0]["data"]["content"].get("explain", {}).get("effect")
    if not effect or effect != plan.get("effect"):
        return
    serialize(db, ws)
    key = uuid5(item.id, "evidence")
    if db.execute("SELECT 1 FROM goals WHERE workspace_id=%s AND goal_id=%s", (ws, key)).fetchone():
        return
    ids = [str(uuid5(key, str(i))) for i in range(len(causes))]
    common = dict(effect=effect, importance=1.0, version=1, progress=0, status="active",
                  verified_success=None, deadline=None, trigger_id=str(item.id))
    root = dict(common, id=str(key), kind="acquire_evidence", observation_id=str(obs),
                title=f"Obtain causal evidence for {effect}", target=len(ids), children=ids,
                retry_id=str(uuid5(key, "retry")))
    goals.save(db, ws, root, "knowledge_gap", item.id)
    for child_id, cause in zip(ids, causes):
        title = f"Obtain prior and strength for {cause}" if cause else "Find a calibrated cause"
        leaf = dict(common, id=child_id, kind="calibration", title=title, cause=cause,
                    parent_id=str(key), depth=1, target=1)
        goals.save(db, ws, leaf, "decompose", goals.revision(ws, key, 1))
    reconcile(db, ws, root)


def selected(db, item):
    if item.type == "reflection.v1" and item.source == "ontological_memory":
        generate(db, item)
    elif item.type == "fact.v1" and (pair := edge(item.data.content)):
        ws = item.workspace_id
        serialize(db, ws)
        for root, in db.execute(goals.CURRENT + " AND g.effect=%s", (ws, pair[0])).fetchall():
            if root.get("kind") == "acquire_evidence" and root["status"] == "active":
                reconcile(db, ws, root)
