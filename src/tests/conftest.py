import pytest
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import MemorySaver
from sqlalchemy import text

from api.main import app
from api.runtime import get_runner
from core.db import SessionLocal, engine
from core.graph.build import build_graph
from core.graph.stubs import StubBackend
from core.runner import Runner


@pytest.fixture
def stub() -> StubBackend:
    return StubBackend()


@pytest.fixture
def runner(stub: StubBackend) -> Runner:
    return Runner(build_graph(stub.deps(), MemorySaver()), SessionLocal)


@pytest.fixture
def client(runner: Runner):
    with engine.begin() as c:
        c.execute(text("TRUNCATE incidents, audit_log"))
    app.dependency_overrides[get_runner] = lambda: runner
    yield TestClient(app)
    app.dependency_overrides.clear()


def pytest_collection_modifyitems(items):
    """Mark every test by the folder it lives in: unit / integration / evals."""
    for item in items:
        parts = item.path.parts
        for folder, marker in (("unit", "unit"), ("integration", "integration"), ("evals", "eval")):
            if folder in parts:
                item.add_marker(getattr(pytest.mark, marker))
