"""Rebuild Beta posteriors from the immutable eligible trials, once per forecast."""
from copy import deepcopy

from registry import invoke


def forecast_inputs(db, observation):
    config = observation.data.content["simulation"]
    scenario = deepcopy(config["scenario"])
    learning = config.get("learning")
    if not learning:
        return scenario, None
    effect = observation.data.content["explain"]["effect"]
    ws = observation.workspace_id
    rows = db.execute("""
        SELECT action,cause,count(*) FILTER (WHERE effective),
               count(*) FILTER (WHERE NOT effective)
        FROM episode_outcomes
        WHERE workspace_id=%s AND cohort=%s AND effect=%s AND effective IS NOT NULL
          AND recorded_at < (SELECT created_at FROM items WHERE workspace_id=%s AND id=%s)
        GROUP BY action,cause
    """, (ws, learning["cohort"], effect, ws, observation.id))
    counts = {(name, cause): (yes,no) for name,cause,yes,no in rows}
    audit = {**learning, "actions": []}
    weight = learning["prior_weight"]
    for action in scenario["actions"]:
        name, cause = action["name"], action["cause"]
        yes, no = counts.get((name, cause), (0,0))
        initial = action["effectiveness"]
        request = {"model_type": "beta_bernoulli", "alpha": initial * weight,
                   "beta": (1 - initial) * weight, "successes": yes, "failures": no}
        if yes + no:
            _, result = invoke(request)
            action["effectiveness"] = result["posterior"]["mean"]
        audit["actions"].append({"name": name, "cause": cause, "initial": initial,
                                 "successes": yes, "failures": no,
                                 "effective_probability": action["effectiveness"]})
    return scenario, audit
