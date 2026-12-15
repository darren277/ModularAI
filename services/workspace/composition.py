"""Translate ontology matches into a binary noisy-OR network."""
from itertools import product
from math import prod
from decimal import Decimal
from uuid import UUID
from typing import Literal
from typing import Annotated

from pydantic import BaseModel, Field

Probability = Annotated[float, Field(strict=True, ge=0, le=1)]
MAX_CAUSES = 8


class Effect(BaseModel, extra="forbid"):
    effect: str = Field(min_length=1, max_length=200)
    leak: Probability


class Parameters(BaseModel, extra="forbid"):
    prior: Probability
    strength: Probability


class Cause(Parameters):
    sources: list[UUID] = Field(min_length=1)


class Ready(Effect):
    status: Literal["ready"]
    causes: dict[str, Cause] = Field(min_length=1, max_length=MAX_CAUSES)


def prepare(observation, result, rows):
    """Freeze supporting parameters at lookup time so replay needs no new lookup."""
    effect = observation["effect"]
    plan = {**observation, "status": result["status"], "causes": {}}
    if result["status"] != "supported":
        return plan
    if len(result["matches"]) > MAX_CAUSES:
        return {**plan, "status": "too_many_causes"}

    missing, conflicts = [], []
    for match in result["matches"]:
        cause = match["object"]
        if cause == effect:
            return {**plan, "status": "self_reference"}
        sources = {}
        for key, triple, params in rows:
            if (triple == dict(subject=cause, predicate="causes", object=effect) or
                    triple == dict(subject=effect, predicate="caused_by", object=cause)):
                if params is not None:
                    sources[str(key)] = Parameters.model_validate(params).model_dump()
        if not sources:
            missing.append(cause)
        elif len({(p["prior"], p["strength"]) for p in sources.values()}) > 1:
            conflicts.append(cause)
        else:
            plan["causes"][cause] = {**next(iter(sources.values())), "sources": list(sources)}
    if missing or conflicts:
        return {**plan, "status": "needs_parameters", "missing": missing, "conflicts": conflicts}
    if observation["leak"] == 0 and not any(
            p["prior"] and p["strength"] for p in plan["causes"].values()):
        return {**plan, "status": "impossible_evidence"}
    return {**plan, "status": "ready"}


def network(plan):
    plan = Ready.model_validate(plan).model_dump()
    causes = plan["causes"]
    if not 1 <= len(causes) <= MAX_CAUSES:
        raise ValueError("Invalid cause count")
    parents = sorted(causes)
    variables = {name: {"type": "binary", "probability_true": causes[name]["prior"]}
                 for name in parents}
    rows = []
    for values in product((False, True), repeat=len(parents)):
        when = dict(zip(parents, values))
        # Independent failure of the background mechanism and every active cause.
        absent = (1 - Decimal(str(plan["leak"]))) * prod(
            1 - Decimal(str(causes[name]["strength"])) for name in parents if when[name])
        rows.append({"when": when, "probability_true": float(1 - absent)})
    effect = plan["effect"]
    if effect in causes:
        raise ValueError("Self-causal edge")
    variables[effect] = {"type": "binary", "parents": parents, "conditional_probabilities": rows}
    return {"model_type": "bayesian_network", "variables": variables,
            "evidence": {effect: True}, "query": parents}
