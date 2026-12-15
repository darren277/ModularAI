"""Stateless adapter for the mounted ontological_memory package."""
from triples import Query, Assertion

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field
from triple_memory import Embedder, Fact, MemoryStore, Reasoner
from triple_memory.seed import seed_predicates

app = FastAPI()
vocabulary = MemoryStore()
seed_predicates(vocabulary, Embedder(force_fallback=True))
predicates = vocabulary.all_predicates()
names = {p.name: p.id for p in predicates.values()}
engine = Reasoner(predicates)


class Request(BaseModel, extra="forbid"):
    query: Query
    facts: list[Assertion] = Field(max_length=64)


@app.get("/capabilities")
def capabilities():
    return {"models": ["triple_query"], "predicates": sorted(names), "max_facts": 64}


@app.post("/query")
def query(request: Request):
    q = request.query
    if q.predicate not in names:
        raise HTTPException(422, "Unknown predicate")
    facts = {}
    for row in request.facts:
        if row.predicate not in names:
            continue
        f = Fact(str(row.id), row.subject, names[row.predicate], row.object)
        facts.setdefault(f.key(), f)
    asserted = list(facts.values())
    matches = []
    for f in asserted + engine.materialize(asserted):
        if f.subject != q.subject or f.predicate != names[q.predicate]:
            continue
        if q.object is not None and q.object != f.object:
            continue
        matches.append({"object": f.object, "inferred": f.inferred,
                        "supports": f.derived_from if f.inferred else [f.id]})
    return {"query": q, "matches": matches, "status": "supported" if matches else "unknown"}


@app.get("/taxonomy")
def browse(concept: str | None = None):
    from triple_memory.metacognition import taxonomy
    return taxonomy(concept)
