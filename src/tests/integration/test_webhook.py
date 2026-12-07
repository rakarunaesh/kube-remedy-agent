import json
from pathlib import Path

from core.config import settings

SAMPLES = Path(__file__).parents[2] / "samples"
HEADERS = {"X-API-Key": settings.api_key}


def load(name: str) -> dict:
    return json.loads((SAMPLES / name).read_text())


def test_requires_api_key(client):
    assert (
        client.post("/webhooks/alertmanager", json=load("alertmanager_firing.json")).status_code
        == 401
    )


def test_creates_then_dedups_then_resolves(client):
    firing = load("alertmanager_firing.json")
    r1 = client.post("/webhooks/alertmanager", json=firing, headers=HEADERS).json()
    assert r1["results"][0]["action"] == "created"
    r2 = client.post("/webhooks/alertmanager", json=firing, headers=HEADERS).json()
    assert r2["results"][0] == {"incident": r1["results"][0]["incident"], "action": "deduped"}
    r3 = client.post(
        "/webhooks/alertmanager", json=load("alertmanager_resolved.json"), headers=HEADERS
    ).json()
    assert r3["results"][0]["action"] == "resolved"
    assert client.get("/incidents?status=resolved", headers=HEADERS).json()[0]["id"] == "inc-0001"
