import routing
import metacognition
import sources
import goals
import hierarchy
import interviews
import json
import os
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

from decision import Decision, Simulation, Label, Learning, Action
from composition import Effect, Evidence, Parameters
from triples import Query as TripleQuery, Assertion
from registry import PROVIDERS, discover

import psycopg
from psycopg.types.json import Jsonb
from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, JsonValue, model_validator

app = FastAPI(title="ModularAI workspace")
app.include_router(goals.router)
app.include_router(sources.router)
app.include_router(metacognition.router)
CANDIDATES = "modularai.workspace.candidates.v1"
SELECTED = "modularai.workspace.selected.v1"
OBSERVATIONS = "modularai.observations.v1"
Unit = Annotated[float, Field(ge=0, le=1, strict=True)]


class CauseTerms(BaseModel, extra="forbid"):
    cause: Label
    aliases: list[Label] = Field(default_factory=list, max_length=12)
    requires: list[Label] = Field(default_factory=list, max_length=12)


class ActionTerms(BaseModel, extra="forbid"):
    action: Label
    aliases: list[Label] = Field(min_length=1, max_length=12)


class LanguageProfile(BaseModel, extra="forbid"):
    entity: Label
    entity_aliases: list[Label] = Field(default_factory=list, max_length=12)
    aliases: list[Label] = Field(default_factory=list, max_length=12)
    explain: Effect
    actions: list[Action] = Field(min_length=1, max_length=32)
    scenario: dict[str, JsonValue] | None = None
    cause_terms: list[CauseTerms] = Field(default_factory=list, max_length=8)
    action_terms: list[ActionTerms] = Field(default_factory=list, max_length=32)
    learning: Learning | None = None

    @model_validator(mode="after")
    def check_causes(self):
        if len({t.cause for t in self.cause_terms}) != len(self.cause_terms):
            raise ValueError("Give each cause one cause_terms entry")
        named = {t.action for t in self.action_terms}
        if len(named) != len(self.action_terms) or not named <= {a.name for a in self.actions}:
            raise ValueError("Give each configured action at most one action_terms entry")
        return self

    @model_validator(mode="after")
    def check_scenario(self):
        if self.scenario is None:
            if self.learning:
                raise ValueError("Learning requires a scenario")
            return self
        # The simulator validates timing. Here the alternatives must stay the same.
        rows = self.scenario.get("actions")
        expected = sorted((a.name, a.cause, a.cost) for a in self.actions)
        if not isinstance(rows, list) or not all(
                isinstance(a, dict) and isinstance(a.get("name"), str) and isinstance(a.get("cause"), str)
                and type(a.get("cost")) is int for a in rows
        ) or sorted((a["name"], a["cause"], a["cost"]) for a in rows) != expected:
            raise ValueError("Scenario must match the profile's action names, causes and costs")
        Simulation(budget=0, scenario=self.scenario, learning=self.learning)
        return self


class Data(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    content: dict[str, JsonValue]
    probability: Unit | None = None
    relevance: Unit = 0.5
    salience: Unit = 0.5
    derived_from: list[UUID] = Field(default_factory=list)


class Item(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: UUID
    workspace_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,100}$")
    source: str = Field(min_length=1, max_length=128)
    type: Literal["observation.v1", "fact.v1", "belief.v1", "hypothesis.v1",
                  "goal.v1", "constraint.v1", "question.v1", "prediction.v1",
                  "plan.v1", "action.v1", "outcome.v1", "reflection.v1"]
    data: Data


    @model_validator(mode="after")
    def check_storage(self):
        if self.type == "constraint.v1" and "language_profile" in self.data.content:
            profile = LanguageProfile.model_validate(self.data.content["language_profile"])
            Decision(budget=0, actions=profile.actions)
        if self.type == "constraint.v1" and "interview_profile" in self.data.content:
            interviews.InterviewProfile.model_validate(self.data.content["interview_profile"])
        if self.type == "fact.v1" and "triple" in self.data.content:
            triple = self.data.content["triple"]
            if not isinstance(triple, dict) or "id" in triple:
                raise ValueError("Expected a triple without an embedded ID")
            Assertion(id=self.id, **triple)
            if "noisy_or" in self.data.content:
                if triple["predicate"] not in ("causes", "caused_by"):
                    raise ValueError("noisy_or requires causes or caused_by")
                Parameters.model_validate(self.data.content["noisy_or"])
        if self.type == "observation.v1" and "explain" in self.data.content:
            if "inference" in self.data.content:
                raise ValueError("Choose explain or inference")
            Evidence.model_validate(self.data.content["explain"])
        if self.type == "observation.v1" and "decision" in self.data.content:
            if "explain" not in self.data.content:
                raise ValueError("A decision requires an explain observation")
            Decision.model_validate(self.data.content["decision"])
            if "learning" in self.data.content:
                # Direct decisions ignore past trials but can still contribute one.
                Learning.model_validate(self.data.content["learning"])
        if self.type == "observation.v1" and "simulation" in self.data.content:
            if "explain" not in self.data.content or "decision" in self.data.content:
                raise ValueError("Simulation requires explain and replaces decision")
            Simulation.model_validate(self.data.content["simulation"])
        if self.type == "observation.v1" and "acquisition" in self.data.content:
            if "explain" not in self.data.content:
                raise ValueError("Acquisition requires explain")
            sources.Acquisition.model_validate(self.data.content["acquisition"])
        if self.type == "question.v1" and "ontology" in self.data.content:
            TripleQuery.model_validate(self.data.content["ontology"])
        if self.type == "observation.v1" and "executive" in self.data.content:
            routing.validate(self.data.content)
        encoded = json.dumps(self.model_dump(mode="json"), ensure_ascii=False, allow_nan=False)
        if len(encoded.encode()) > 524288 or "\\u0000" in encoded:
            raise ValueError("Item exceeds 512 KiB or contains a null character")
        return self


def connect():
    return psycopg.connect(os.environ["DATABASE_URL"])


def enqueue(db, topic, event):
    db.execute("INSERT INTO outbox(topic,event) VALUES (%s,%s)", (topic, Jsonb(event)))


class Conflict(Exception):
    pass


def store(db, item, publish):
    event = item.model_dump(mode="json")
    key = (item.workspace_id, item.id)
    inserted = db.execute(
        "INSERT INTO items(workspace_id,id,event) VALUES (%s,%s,%s) ON CONFLICT DO NOTHING",
        (*key, Jsonb(event))).rowcount
    if inserted and publish:
        enqueue(db, CANDIDATES, event)
    row = db.execute("SELECT event,status FROM items WHERE workspace_id=%s AND id=%s FOR UPDATE",
                     key).fetchone()
    if row[0] != event:
        raise Conflict()
    return row[1]


def decide(db, item):
    if store(db, item, publish=False) != "pending":
        return
    score = (item.data.relevance + item.data.salience) / 2
    attention = goals.attention(db, item, score)
    if attention:
        score += attention["boost"]
    status = "selected" if score >= 0.5 else "deferred"
    db.execute("UPDATE items SET score=%s,status=%s,attention=%s WHERE workspace_id=%s AND id=%s",
               (score, status, Jsonb(attention) if attention else None, item.workspace_id, item.id))
    if status == "selected":
        enqueue(db, SELECTED, item.model_dump(mode="json"))
        hierarchy.selected(db, item)
    metacognition.monitor(db, item)


@app.get("/capabilities")
def capabilities():
    providers = []
    for name in PROVIDERS:
        try:
            providers.append({**discover(name), "available": True})
        except (OSError, ValueError, KeyError):
            providers.append({"provider": name, "available": False, "models": []})
    return providers


@app.post("/items")
def submit(item: Item):
    try:
        with connect() as db:
            return {"id": item.id, "status": store(db, item, publish=True)}
    except Conflict:
        raise HTTPException(409, "ID already used for different content")


@app.get("/workspaces/{workspace_id}/language-profiles")
def language_profiles(workspace_id: str):
    with connect() as db:
        rows = db.execute("""
            SELECT id,event->'data'->'content'->'language_profile' FROM items
            WHERE workspace_id=%s AND status='selected' AND event->>'type'='constraint.v1'
              AND event->'data'->'content' ? 'language_profile'
            ORDER BY id LIMIT 33
        """, (workspace_id,)).fetchall()
        if len(rows) > 32:
            raise HTTPException(409, "Too many language profiles")
        return [dict(id=key, profile=LanguageProfile.model_validate(profile))
                for key, profile in rows]


@app.get("/workspaces/{workspace_id}/items/{item_id}")
def item_by_id(workspace_id: str, item_id: UUID):
    with connect() as db:
        row = db.execute("SELECT event,status FROM items WHERE workspace_id=%s AND id=%s",
                         (workspace_id, item_id)).fetchone()
    if not row:
        raise HTTPException(404, "Item not found")
    return dict(event=row[0], status=row[1])


@app.get("/workspaces/{workspace_id}/items")
def items(workspace_id: str, limit: int = Query(50, ge=1, le=200)):
    with connect() as db:
        rows = db.execute("""
            SELECT event,status,score,created_at,attention FROM items WHERE workspace_id=%s
            ORDER BY created_at DESC,id LIMIT %s""", (workspace_id, limit))
        return [dict(event=e, status=s, score=p, created_at=t, attention=a) for e,s,p,t,a in rows]


if __name__ == "__main__":
    with connect() as db:
        db.execute(Path(__file__).with_name("schema.sql").read_text())
else:
    from episodes import register
    register(app)
    interviews.register(app, connect)
    import conversations
    conversations.register(app)
