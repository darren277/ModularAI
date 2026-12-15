"""Budgeted evidence lookup for selected, opted-in acquisition goals."""
import asyncio
import json
import math
import os
import sys
from uuid import UUID, uuid5

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

import goals
import hierarchy
import executive
from metacognition import forecast
from composition import Parameters
from workspace import Item, connect, store


def track_record(db, ws):
    rows = db.execute("""
        SELECT DISTINCT ON (trial->>'id') trial->>'id',trial->>'provider',(trial->>'hit')::boolean
        FROM investigations a JOIN items i ON i.workspace_id=a.workspace_id AND i.id=a.report_id
        CROSS JOIN LATERAL jsonb_array_elements(i.event->'data'->'content'->'trials') trial
        WHERE a.workspace_id=%s
    """, (ws,))
    totals, tried = {}, set()
    for key, provider, hit in rows:
        tried.add(key)
        totals.setdefault(provider, [0, 0])[0 if hit else 1] += 1
    return totals, tried


def candidates(offers, questions, policy, history):
    totals, tried = history
    bids = []
    for offer in offers:
        if offer["id"] in tried:
            continue
        cause = offer["cause"]
        if cause not in questions and None not in questions:
            continue
        prior = policy["hypotheses"].get(cause, policy["hypotheses"].get("*"))
        if not prior:
            continue
        entropy = -sum(p * math.log2(p) for p in prior if p)
        hits, misses = totals.get(offer["provider"], (0, 0))
        # Beta(1,1) posterior predictive probability of retrieving a record.
        hit = (hits + 1) / (hits + misses + 2)
        if entropy > 0:
            bids.append({**offer, "group": 0 if None in questions else questions.index(cause),
                         "hits": hits, "misses": misses, "hit_probability": hit,
                         "entropy_bits": entropy, "gain": hit * entropy})
    return bids


async def run(session, effect, questions, policy, history, root, children, ws):
    await session.initialize()
    tools = {tool.name for tool in (await session.list_tools()).tools}
    if not {"discover_sources", "lookup_calibration"} <= tools:
        raise RuntimeError("Required evidence tools unavailable")

    async def call(name, args):
        result = await session.call_tool(name, args)
        if result.isError:
            raise RuntimeError(f"MCP lookup failed: {name}")
        return json.loads(result.content[0].text)

    catalog = await call("discover_sources", {"effect": effect})
    bids = candidates(catalog["offers"], questions, policy, history)
    control = policy.get("regulation")
    regulation = executive.Regulation.model_validate(control) if control else None
    if regulation:
        with connect() as db:
            executive.assess(bids, executive.experience(db, ws), regulation)
    decisions = []
    remaining = policy["budget"]
    stop_reason = "no_eligible_sources" if not bids else None
    rounds, trials, facts = [], [], []
    available = list(bids)
    while available:
        available = [b for b in available if b["cost"] <= remaining]
        if not available:
            stop_reason = "budget_exhausted" if not remaining else "no_affordable_source"
            break
        chosen, audit = await asyncio.to_thread(executive.choose, available, remaining, regulation)
        if audit:
            decisions.append(audit)
        if not chosen:
            stop_reason = (audit or {}).get("stop_reason") or "no_allocation"
            break
        by_id = {b["id"]: b for b in available}
        selected = [key for o in chosen for key in o["ids"]]
        metric = "regulated_score" if regulation and regulation.mode == "adaptive" else "expected_bits"
        rounds.append({"solver": "pulp_cbc", "chosen": selected,
                       metric: sum(o["gain"] for o in chosen)})
        finished = set()
        for option in chosen:
            records = []
            for key in option["ids"]:
                bid = by_id[key]
                child_id = children[questions[bid["group"]]]
                if regulation and regulation.mode == "adaptive":
                    bid["strategy"] = "corroborate.v1" if len(option["ids"]) == 2 else "adaptive.v1"
                attempt = await asyncio.to_thread(forecast, ws, root, child_id, bid, remaining)
                result = await call("lookup_calibration", {"source_id": key})
                raw = result["calibration"]
                calibration = Parameters.model_validate(raw).model_dump() if raw is not None else None
                remaining -= bid["cost"]
                trial = {"attempt_id": attempt, "id": key, "provider": bid["provider"],
                         "cause": bid["cause"], "cost": bid["cost"], "hit": calibration is not None}
                trials.append(trial)
                records.append((bid, trial, calibration))

            if any(params is None for _, _, params in records):
                for _, trial, params in records:
                    if params is not None:
                        trial["disposition"] = "unconfirmed"
                continue
            finished.add(option["group"])
            primary, _, params = records[0]
            if any(other != params for _, _, other in records):
                for _, trial, _ in records:
                    trial["disposition"] = "disagreement"
                continue
            if len(records) > 1:
                primary["corroborated_by"] = records[1][0]["id"]
                records[1][1]["shared_fact"] = primary["id"]
            facts.append((primary, params))
        available = [b for b in available if b["id"] not in selected and b["group"] not in finished]

    report = {"budget": policy["budget"], "spent": policy["budget"] - remaining,
              "offers": bids, "rounds": rounds, "trials": trials}
    if regulation:
        if any(t.get("disposition") == "disagreement" for t in trials):
            stop_reason = "request_independent_adjudication"
        report["executive"] = {"stop_reason": stop_reason,"policy": regulation.model_dump(), "decisions": decisions,
                               "unspent": remaining}
    return report, facts


async def lookup(ws, *args):
    params = StdioServerParameters(command=sys.executable, args=["evidence_mcp.py"],
                                   env={"DATABASE_URL": os.environ["DATABASE_URL"],
                                        "EVIDENCE_WORKSPACE": ws})
    async with asyncio.timeout(100):
        async with stdio_client(params) as (reader, writer):
            async with ClientSession(reader, writer) as session:
                return await run(session, *args, ws=ws)


def investigate(item):
    if item.type != "goal.v1" or item.source != "goals":
        return
    state = item.data.content
    if state.get("kind") != "acquire_evidence" or state.get("status") != "active":
        return
    if not isinstance(state.get("id"), str):
        return
    ws, key = item.workspace_id, UUID(state["id"])
    if item.id != goals.revision(ws, key, state.get("version")):
        return
    with connect() as db:
        row = db.execute(goals.CURRENT + " AND g.goal_id=%s", (ws, key)).fetchone()
        if not row or row[0]["status"] != "active" or row[0].get("kind") != "acquire_evidence":
            return
        root = row[0]
        if db.execute("SELECT 1 FROM investigations WHERE workspace_id=%s AND goal_id=%s",
                      (ws,key)).fetchone():
            return
        policy = db.execute("""SELECT event->'data'->'content'->'acquisition' FROM items
                              WHERE workspace_id=%s AND id=%s""", (ws, root["observation_id"])).fetchone()[0]
        if not policy:
            return
        children = {s["cause"]: s["id"] for s, in db.execute(goals.CURRENT + " AND g.effect=%s",
                     (ws, root["effect"])) if s.get("parent_id") == str(key) and s["status"] == "active"}
        questions = sorted(children)
        history = track_record(db, ws)

    report, facts = asyncio.run(lookup(ws, root["effect"], questions, policy, history, root, children))
    with connect() as db:
        hierarchy.serialize(db, ws)
        current = goals.lock_goal(db, ws, key)
        if current["version"] != root["version"] or current["status"] != "active":
            return
        report_id = uuid5(key, "investigation")
        if db.execute("SELECT 1 FROM investigations WHERE workspace_id=%s AND goal_id=%s",
                      (ws,key)).fetchone():
            return
        resolved = {bid["cause"] for bid, _ in facts}
        outstanding = [q for q in questions if q not in resolved and (q or not resolved)]
        report.update(goal_id=str(key), effect=root["effect"], requested=questions,
                      outstanding=outstanding, status="incomplete" if outstanding else "retrieved")
        event = Item(id=report_id, source="acquisition", type="reflection.v1", workspace_id=ws,
                     data={"content": report, "derived_from": [goals.revision(ws,key,root["version"])]})
        store(db, event, publish=True)
        db.execute("INSERT INTO investigations VALUES (%s,%s,%s)", (ws,key,report_id))
        for trial in report["trials"]:
            db.execute("""UPDATE meta_attempts SET hit=%s,disposition=%s,fact_id=%s
                          WHERE workspace_id=%s AND attempt_id=%s
                          AND hit IS NULL""", (trial["hit"], trial.get("disposition"),
                          uuid5(report_id, trial.get("shared_fact", trial["id"])), ws, trial["attempt_id"]))
        for bid, params in facts:
            content = {"triple": {"subject": bid["cause"], "predicate": "causes",
                                  "object": root["effect"]}, "noisy_or": params,
                       "source_id": bid["id"], "provider": bid["provider"]}
            if "corroborated_by" in bid:
                content["corroborated_by"] = bid["corroborated_by"]
            fact = Item(id=uuid5(report_id, bid["id"]), workspace_id=ws, source="acquisition",
                        type="fact.v1", data={"content": content, "derived_from": [report_id]})
            store(db, fact, publish=True)
