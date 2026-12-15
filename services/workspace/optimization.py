"""Local decision adapter using optimal's validated solver interface."""
from typing import Annotated

from fastapi import FastAPI
from pydantic import Field

from chalicelib.solvers import solve
from decision import Decision, Label

app = FastAPI()


class Problem(Decision):
    probabilities: dict[Label, Annotated[float, Field(strict=True, ge=0, le=1)]]


@app.get("/capabilities")
def capabilities():
    return {"models": ["expected_utility"], "solver": "pulp_cbc", "max_actions": 32}


@app.post("/decide")
def optimize(problem: Problem):
    missing = sorted({a.cause for a in problem.actions} - problem.probabilities.keys())
    if missing:
        return {"status": "missing_probabilities", "missing": missing, "recommendation": None}

    options = []
    for a in problem.actions:
        p = problem.probabilities[a.cause]
        net = round(p * a.if_present + (1 - p) * a.if_absent - a.cost, 6)
        options.append({**a.model_dump(), "probability": p, "expected_net": net,
                        "affordable": a.cost <= problem.budget})
    # An all-zero solution means defer. Costs and utilities share a unit.
    result = solve({
        "meta": {"solver": "pulp_cbc", "sense": "maximize"},
        "variables": [{"name": f"action{i}", "type": "binary"} for i in range(len(options))],
        "parameters": {"value": [o["expected_net"] for o in options],
                       "cost": [o["cost"] for o in options], "budget": problem.budget,
                       "ones": [1] * len(options)},
        "objective": "dot(value, x)",
        "constraints": [{"type": "ineq", "expr": "budget - dot(cost, x)"},
                        {"type": "ineq", "expr": "1 - dot(ones, x)"}],
    })
    answer = {"status": result["status"], "solver": result["solver"],
              "budget": problem.budget, "options": options, "recommendation": None}
    if result["status"] != "optimal":
        return answer
    chosen = [o for o, x in zip(options, result["x"]) if x > 0.5]
    best = max([0] + [o["expected_net"] for o in options if o["affordable"]])
    if best == 0:
        return {**answer, "expected_net": 0, "reason": "no_positive_affordable_action"}
    if len(chosen) != 1 or not chosen[0]["affordable"] or chosen[0]["expected_net"] != best:
        return {**answer, "status": "unverified_solution"}
    return {**answer, "recommendation": chosen[0]["name"], "expected_net": best}
