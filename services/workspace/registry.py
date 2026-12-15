"""Resolve advertised model names against configured providers."""
import json
import os
from urllib.request import Request, urlopen

PROVIDERS = {
    "bayesian": os.getenv("BAYESIAN_URL", "http://bayesian:8080"),
    "forward_simulation": os.getenv("SIMULATION_URL", "http://simulator:8000"),
    "optimal": os.getenv("OPTIMAL_URL", "http://optimal:8000"),
    "ontological_memory": os.getenv("ONTOLOGY_URL", "http://ontology:8000"),
}


if os.getenv("SEMANTIC_URL"):
    PROVIDERS["semantic"] = os.environ["SEMANTIC_URL"]

if os.getenv("LINGUISTIC_URL"):
    PROVIDERS["linguistic"] = os.environ["LINGUISTIC_URL"]


def discover(provider):
    with urlopen(PROVIDERS[provider] + "/capabilities", timeout=8) as response:
        info = json.load(response)
    if provider != "bayesian":
        return {"provider": provider, **info}
    return {"provider": provider, "models": info["models"],
            "max_binary_nodes": info["max_binary_nodes"]}


def post(provider, path, payload):
    call = Request(PROVIDERS[provider] + path, json.dumps(payload).encode(),
                   {"Content-Type": "application/json"})
    with urlopen(call, timeout=30) as response:
        return json.load(response)


def invoke(request):
    if request.get("model_type") not in discover("bayesian")["models"]:
        raise ValueError("Unsupported inference model")
    return "bayesian", post("bayesian", "/inference", request)
