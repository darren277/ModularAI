"""Workspace-local semantic retrieval and symbolic association."""
import json
import os
from contextlib import asynccontextmanager
from urllib.request import Request, urlopen

import psycopg
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from registry import discover, post
from workspace import connect, language_profiles

MODEL = "CompendiumLabs/bge-small-en-v1.5-gguf:Q8_0"
MIN_SCORE = 0.77
MARGIN = 0.04


def vectors():
    return psycopg.connect(os.environ["VECTOR_URL"], connect_timeout=4)


@asynccontextmanager
async def lifespan(app):
    with vectors() as db:
        db.execute("CREATE EXTENSION IF NOT EXISTS vector")
        db.execute("""
            CREATE TABLE IF NOT EXISTS semantic_terms (
                workspace_id text NOT NULL, model text NOT NULL, term text NOT NULL,
                embedding vector(384) NOT NULL,
                PRIMARY KEY (workspace_id,model,term)
            )
        """)
    yield


app = FastAPI(title="Semantic memory", lifespan=lifespan)


class Recall(BaseModel, extra="forbid"):
    workspace_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,100}$")
    text: str = Field(min_length=1, max_length=200, pattern=r"\S")
    entity: str | None = Field(default=None, min_length=1, max_length=200)
    predicate: str = Field(default="caused_by", min_length=1, max_length=100)
    limit: int = Field(default=5, ge=1, le=10, strict=True)


@app.get("/capabilities")
def capabilities():
    return {"provider": "semantic", "models": ["recall.v1"], "encoder": MODEL,
            "dimensions": 384, "min_score": MIN_SCORE, "min_margin": MARGIN}


def embed(terms):
    request = Request("http://embeddings:8080/v1/embeddings",
                      json.dumps({"input": terms, "model": MODEL}).encode(),
                      {"Content-Type": "application/json"})
    with urlopen(request, timeout=15) as response:
        rows = sorted(json.load(response)["data"], key=lambda r: r["index"])
    if [r["index"] for r in rows] != list(range(len(terms))):
        raise ValueError("Invalid embedding batch")
    return [json.dumps(row["embedding"], allow_nan=False) for row in rows]


def scores(ws, terms, text):
    # Recheck eligibility against the selected snapshot on every read. Query text
    # is transient. The cache contains only labels from durable workspace data.
    with vectors() as db:
        keys = (ws, MODEL, sorted(terms))
        known = db.execute("""
            SELECT term FROM semantic_terms
            WHERE workspace_id=%s AND model=%s AND term=ANY(%s)
        """, keys).fetchall()
        missing = sorted(terms.difference(t for t, in known))
        for start in range(0, len(missing), 16):
            batch = missing[start:start+16]
            values = embed(batch)
            with db.cursor() as cursor:
                cursor.executemany("""
                    INSERT INTO semantic_terms VALUES (%s,%s,%s,%s::vector)
                    ON CONFLICT DO NOTHING
                """, [(ws, MODEL, t, v) for t, v in zip(batch, values, strict=True)])
        query, = embed([text])
        return dict(db.execute("""
            SELECT term, 1 - (embedding <=> %s::vector) AS similarity
            FROM semantic_terms WHERE workspace_id=%s AND model=%s AND term=ANY(%s)
        """, (query, *keys)).fetchall())


def episodes(ws, concept, entity):
    """Link prior plans by their original observation, without treating plans as outcomes."""
    with connect() as db:
        rows = db.execute("""
            SELECT p.id, p.event#>>'{data,content,decision,recommendation}',
                   o.id, o.event#>>'{data,content,entity}', r.outcome_id,
                   result.event#>'{data,content,report,actual_net}'
            FROM items p JOIN items o ON o.workspace_id=p.workspace_id
              AND o.id::text=p.event#>>'{data,derived_from,1}'
            LEFT JOIN episode_outcomes r ON r.workspace_id=p.workspace_id AND r.plan_id=p.id
            LEFT JOIN items result ON result.workspace_id=p.workspace_id AND result.id=r.outcome_id
            WHERE p.workspace_id=%s AND p.status='selected' AND o.status='selected'
              AND p.event->>'source'='optimal' AND p.event->>'type'='plan.v1'
              AND o.event->>'type'='observation.v1'
              AND o.event#>>'{data,content,explain,effect}'=%s
              AND (%s::text IS NULL OR o.event#>>'{data,content,entity}'=%s)
            ORDER BY p.created_at DESC,p.id LIMIT 3
        """, (ws, concept, entity, entity)).fetchall()
    return [dict(plan_id=k, recommended=a, observation_id=obs, entity=name,
                 outcome_id=outcome, reported_net=net)
            for k, a, obs, name, outcome, net in rows]


def retrieve(body):
    ws = body.workspace_id
    info = discover("ontological_memory")
    if body.predicate not in info["predicates"]:
        raise HTTPException(422, "Unknown ontology predicate")
    profiles = language_profiles(ws)
    with connect() as db:
        rows = db.execute("""
            SELECT id,event->'data'->'content'->'triple' FROM items
            WHERE workspace_id=%s AND status='selected' AND event->>'type'='fact.v1'
              AND event->'data'->'content' ? 'triple'
            ORDER BY created_at,id LIMIT %s
        """, (ws, info["max_facts"] + 1)).fetchall()
    if len(rows) > info["max_facts"]:
        raise HTTPException(409, "Ontology fact capacity exceeded")
    facts = [dict(triple, id=str(key)) for key, triple in rows]
    candidates = {}
    for row in profiles:
        p = row["profile"]
        if body.entity is None:
            label = p.explain.effect
            entry = candidates.setdefault("term:" + label, dict(concept=label, terms=[label], sources=[]))
            entry["sources"].append(str(row["id"]))
            entry["terms"].extend(p.aliases)
        elif body.entity == p.entity:
            candidates[str(row["id"])] = dict(concept=p.explain.effect, entity=p.entity,
                profile_id=str(row["id"]), terms=[p.explain.effect, *p.aliases], sources=[str(row["id"])])
    if body.entity is None:
        for fact in facts:
            for label in (fact["subject"], fact["object"]):
                entry = candidates.setdefault("term:" + label, dict(
                    concept=label, terms=[label], sources=[]))
                if fact["id"] not in entry["sources"]:
                    entry["sources"].append(fact["id"])
    response = {"encoder": MODEL, "status": "unknown", "matches": []}
    if not candidates:
        return response
    similarity = scores(ws, {t for c in candidates.values() for t in c["terms"]}, body.text)
    for c in candidates.values():
        c["matched_term"] = max(c.pop("terms"), key=similarity.get)
        c["score"] = similarity[c["matched_term"]]
    ranked = sorted(candidates.values(), key=lambda c: -c["score"])
    if ranked[0]["score"] >= MIN_SCORE:
        response["status"] = "matched"
        if len(ranked) > 1 and ranked[0]["score"] - ranked[1]["score"] < MARGIN:
            response["status"] = "ambiguous"
    links = {}
    for candidate in ranked[:body.limit]:
        label = candidate["concept"]
        if label not in links:
            query = {"subject": label, "predicate": body.predicate}
            links[label] = post("ontological_memory", "/query", {"facts": facts, "query": query})
        candidate["associations"] = links[label]
        candidate["episodes"] = episodes(ws, label, body.entity)
        response["matches"].append(candidate)
    return response


@app.post("/recall")
def recall(body: Recall):
    try:
        return retrieve(body)
    except (psycopg.Error, OSError, KeyError, ValueError, TypeError) as exc:
        raise HTTPException(503, "Semantic index, encoder or ontology unavailable") from exc
