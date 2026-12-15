"""Choose bounded lookup strategies from the workspace's completed reviews."""
from collections import defaultdict
from itertools import combinations
from math import prod
from typing import Literal

from pydantic import BaseModel, Field

from registry import post


class Regulation(BaseModel, extra="forbid"):
    mode: Literal["shadow", "adaptive"]
    verification: Literal["on_warning", "always", "never"] = "on_warning"
    min_reviews: int = Field(default=2, strict=True, ge=1, le=100)
    min_gain_per_cost: float = Field(default=0, strict=True, ge=0, le=4)


def experience(db, ws):
    """Count only attributed, terminal outcomes. A miss already affects availability."""
    rows = db.execute("""
        SELECT i.id,i.event->'data'->'content'
        FROM meta_attempts a JOIN items i ON i.workspace_id=a.workspace_id AND i.id=a.review_id
        WHERE a.workspace_id=%s AND a.hit AND a.forecast->>'task'='obtain_calibration'
        ORDER BY a.forecast_at DESC,a.attempt_id
    """, (ws,))
    records = defaultdict(list)
    for key, review in rows:
        prediction = review["forecast"]
        if not review["attributed"] or review["retry_status"] not in ("belief_produced","blocked","conflict"):
            continue
        group = records[prediction["provider"], prediction["cause"]]
        if len(group) < 100:
            group.append((str(key), review["retry_status"]))
    return records


def assess(bids, reviews, policy):
    for bid in bids:
        history = reviews.get((bid["provider"], bid["cause"]), [])
        n = len(history)
        good = sum(status == "belief_produced" for _, status in history)
        enough = n >= policy.min_reviews
        # Discount unresolved inferences without estimating the source's truthfulness.
        weight = (1 + good) / (1 + n) if enough else 1.0
        warning = enough and good * 2 < n
        bid["assessment"] = {
            "review_ids": [key for key, _ in history], "supported": good,
            "sample_size": n, "weight": weight, "warning": warning,
            "verify": policy.verification == "always" or
                      (policy.verification == "on_warning" and warning),
        }


def option(members):
    # Joint availability assumes independent providers. Agreement is checked after lookup.
    score = members[0]["entropy_bits"] * prod(b["hit_probability"] for b in members)
    score *= min(b["assessment"]["weight"] for b in members)
    return {"group": members[0]["group"], "cost": sum(b["cost"] for b in members),
            "gain": score, "ids": [b["id"] for b in members]}


def alternatives(bids, remaining, policy):
    singles = [option([b]) for b in bids if not b["assessment"]["verify"]]
    pairs = [option([a,b]) for a,b in combinations(bids,2)
             if a["cause"] == b["cause"] and a["provider"] != b["provider"]
             and (a["assessment"]["verify"] or b["assessment"]["verify"])]
    feasible = [o for o in singles + pairs if o["cost"] <= remaining]
    eligible = [o for o in feasible if o["gain"] / o["cost"] >= policy.min_gain_per_cost]
    if not feasible:
        return [], "no_affordable_corroboration"
    if not eligible:
        return [], "below_gain_threshold"
    return eligible, None


def allocate(options, budget):
    if not options:
        return []
    payload = {"budget": budget,
               "bids": [{k: b[k] for k in ("cost","gain","group")} for b in options]}
    allocation = post("optimal", "/investigate", payload)
    chosen = [options[i] for i in allocation["chosen"]]
    if (sum(o["cost"] for o in chosen) > budget or
            len({o["group"] for o in chosen}) != len(chosen)):
        raise RuntimeError("Invalid investigation allocation")
    return chosen


def choose(bids, remaining, policy):
    base = allocate([dict(b, ids=[b["id"]]) for b in bids], remaining)
    if not policy:
        return base, None
    options, stop = alternatives(bids, remaining, policy)
    proposed = allocate(options, remaining)
    actual = proposed if policy.mode == "adaptive" else base
    baseline = [o["ids"] for o in base]
    proposed_ids = [o["ids"] for o in proposed]
    if not proposed:
        action = "stop"
    elif any(len(ids) == 2 for ids in proposed_ids):
        action = "corroborate"
    elif sorted(baseline) != sorted(proposed_ids):
        action = "switch"
    else:
        action = "continue"
    return actual, {"baseline": baseline, "proposed": proposed_ids, "action": action,
                    "proposed_score": sum(o["gain"] for o in proposed),
                    "stop_reason": stop, "remaining": remaining,
                    "executed": [o["ids"] for o in actual]}
