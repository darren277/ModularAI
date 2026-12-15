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


class Simulation(BaseModel, extra="forbid"):
    budget: Amount
    scenario: dict
