"""Deterministic routing for selected explain observations."""
from typing import Literal
from pydantic import BaseModel, Field
from decision import Decision


class Policy(BaseModel, extra="forbid"):
    mode: Literal["shadow", "adaptive"]
    max_stages: int = Field(default=4, strict=True, ge=1, le=4)
    direct: Decision | None = None
    simulation_uncertainty: float = Field(default=0.5, strict=True, ge=0, le=1)


def validate(content):
    if "explain" not in content:
        raise ValueError("Executive routing requires explain")
    policy = Policy.model_validate(content["executive"])
    if policy.direct:
        sim = content.get("simulation")
        if not sim or sim.get("learning") or sim["budget"] != policy.direct.budget:
            raise ValueError("Direct alternative requires matching simulation budget without learning")
        actions = sim["scenario"].get("actions")
        expected = {a.name: (a.cause, a.cost) for a in policy.direct.actions}
        if not isinstance(actions, list) or len(actions) != len(expected) or any(
            not isinstance(a, dict) or not isinstance(a.get("name"), str)
            or expected.get(a["name"]) != (a.get("cause"), a.get("cost")) for a in actions
        ) or len({a["name"] for a in actions}) != len(expected):
            raise ValueError("Alternatives must match on action names, causes and costs")


def trace(policy, baseline, proposed, reason, **metrics):
    return dict(mode=policy.mode, baseline=baseline, proposed=proposed, reason=reason,
                selected=proposed if policy.mode == "adaptive" else baseline, **metrics)


def symbolic(content, plan, retry):
    policy = Policy.model_validate(content["executive"])
    status = plan["status"]
    gap = status == "unknown" or (status == "needs_parameters" and not plan.get("conflicts"))
    baseline = "stop"
    if status == "ready":
        baseline = "infer"
    elif gap and not retry:
        baseline = "acquire" if "acquisition" in content else "request_evidence"
    if policy.max_stages == 1:
        return trace(policy, baseline, "stop", "symbolic_only")
    return trace(policy, baseline, baseline, status)


def evaluate(content, posterior):
    policy = Policy.model_validate(content["executive"])
    sim = "simulation" in content
    baseline = "simulate_then_optimize" if sim else "optimize" if "decision" in content else "stop"
    if baseline == "stop" or policy.max_stages == 2:
        return trace(policy, baseline, "stop", "belief_only")
    actions = (policy.direct.model_dump() if policy.direct else
               content["simulation"]["scenario"] if sim else content["decision"]).get("actions")
    if not isinstance(actions, list) or not actions or any(
        not isinstance(a, dict) or not isinstance(a.get("cause"), str)
        or a["cause"] not in posterior for a in actions
    ):
        return trace(policy, baseline, "stop", "missing_action_evidence")
    probabilities = [posterior[a["cause"]]["true"] for a in actions]
    uncertainty = max(2 * min(p, 1-p) for p in probabilities)
    route, reason = baseline, "requested_path"
    if sim and policy.direct:
        if policy.max_stages == 3:
            route, reason = "optimize", "stage_limit"
        elif uncertainty < policy.simulation_uncertainty:
            route, reason = "optimize", "low_cause_uncertainty"
        else:
            reason = "high_cause_uncertainty"
    elif sim and policy.max_stages == 3:
        route, reason = "simulate", "prediction_only"
    return trace(policy, baseline, route, reason, uncertainty=uncertainty)
