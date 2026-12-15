"""Shared input contract for a single optional action."""
from typing import Annotated
from pydantic import BaseModel, Field, model_validator

Label = Annotated[str, Field(min_length=1, max_length=200, pattern=r"\S")]
Amount = Annotated[int, Field(strict=True, ge=0, le=10**8)]
Payoff = Annotated[float, Field(strict=True, ge=-10**8, le=10**8)]


class Action(BaseModel, extra="forbid"):
    name: Label
    cause: Label
    cost: Amount
    if_present: Payoff
    if_absent: Payoff


class Decision(BaseModel, extra="forbid"):
    budget: Amount
    actions: list[Action] = Field(min_length=1, max_length=32)

    @model_validator(mode="after")
    def distinct(self):
        if len({a.name for a in self.actions}) != len(self.actions):
            raise ValueError("Action names must be unique")
        return self


class Learning(BaseModel, extra="forbid"):
    cohort: Label
    prior_weight: float = Field(strict=True, ge=0.001, le=1000000)


class Simulation(BaseModel, extra="forbid"):
    budget: Amount
    scenario: dict
    learning: Learning | None = None

    @model_validator(mode="after")
    def valid_prior(self):
        if self.learning:
            actions = self.scenario.get("actions")
            if not isinstance(actions, list) or not actions or len(actions) > 32:
                raise ValueError("Learning requires 1 to 32 actions")
            for action in actions:
                p = action.get("effectiveness") if isinstance(action, dict) else None
                if type(p) not in (float, int) or not 0 < p < 1:
                    raise ValueError("Learning requires initial effectiveness strictly between 0 and 1")
                if not all(isinstance(action.get(k), str) for k in ("name", "cause")):
                    raise ValueError("Learning requires named actions and causes")
        return self
