"""Resolve advertised model names against configured providers."""
import json
import os
from urllib.request import Request, urlopen

PROVIDERS = {"bayesian": os.getenv("BAYESIAN_URL", "http://bayesian:8080")}


def discover(provider):
    with urlopen(PROVIDERS[provider] + "/capabilities", timeout=8) as response:
        info = json.load(response)
    return {"provider": provider, "models": info["models"],
            "max_binary_nodes": info["max_binary_nodes"]}


def invoke(request):
    for provider in PROVIDERS:
        if request.get("model_type") in discover(provider)["models"]:
            call = Request(PROVIDERS[provider] + "/inference", json.dumps(request).encode(),
                           {"Content-Type": "application/json"})
            with urlopen(call, timeout=30) as response:
                return provider, json.load(response)
    raise ValueError("No provider supports requested model")
