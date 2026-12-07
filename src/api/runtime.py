"""Builds the Runner once at startup (graph + Postgres checkpointer) and hands it to routes."""

import dataclasses
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, HTTPException

from core.config import settings
from core.db import SessionLocal
from core.graph.build import build_graph
from core.graph.checkpoint import postgres_saver
from core.graph.deps import Deps
from core.graph.stubs import StubBackend
from core.knowledge import MemoryStore
from core.live import build_live
from core.notify import console_notify
from core.runner import Runner
from core.tracing import setup_tracing

_runner: Runner | None = None
_reader: Any = None  # read-only cluster reader (live backend only), used by the SRE reports


def make_deps() -> Deps:
    """Stub backend: fake evidence and fake LLM, so the whole flow runs with no cluster or keys."""
    return dataclasses.replace(StubBackend().deps(), notify=console_notify)


def file_token_or(path: str | None, static: str | None):
    from auth.base import file_token

    return file_token(path) if path else static


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    global _runner, _reader
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    setup_tracing()
    with postgres_saver() as saver:
        if settings.backend == "live":
            executor = None
            mcp_token = file_token_or(settings.mcp_k8s_token_file, settings.mcp_k8s_token)
            executor_token = file_token_or(settings.executor_token_file, settings.executor_token)
            if (
                settings.identity_mode == "spiffe"
            ):  # own SPIFFE ID per call, one audience per service
                from auth.workload import WorkloadApi

                api = WorkloadApi()  # socket from SPIFFE_ENDPOINT_SOCKET
                mcp_token = api.token_provider(settings.spiffe_mcp_audience)
                executor_token = api.token_provider(settings.spiffe_executor_audience)
            if settings.executor_url:
                from adapters.executor_client import McpExecutor

                executor = McpExecutor(
                    settings.executor_url,
                    settings.executor_approval_secret or "",
                    executor_token,
                    settings.mcp_timeout_seconds,
                )
            live = build_live(
                executor=executor,
                use_memory=settings.use_memory,
                pipeline=settings.pipeline,
                kube_context=settings.kube_context,
                mcp_url=settings.mcp_k8s_url,
                mcp_token=mcp_token,
                mcp_timeout=settings.mcp_timeout_seconds,
            )
            graph = build_graph(live.deps, saver, policy=live.policy)
            _reader = live.k8s
            usage = live.usage
        else:
            graph, usage = build_graph(make_deps(), saver), None
        memory = MemoryStore(SessionLocal) if settings.use_memory else None
        _runner = Runner(graph, SessionLocal, settings.approval_ttl_minutes, usage, memory)
        yield
    _runner = None
    _reader = None


def get_reader() -> Any:
    """The read-only cluster reader for the SRE reports. Only exists with BACKEND=live."""
    if _reader is None:
        raise HTTPException(
            status_code=503,
            detail="cluster reports need BACKEND=live (no cluster reader in stub mode)",
        )
    return _reader


def get_runner() -> Runner:
    if _runner is None:
        raise HTTPException(status_code=503, detail="runner not ready")
    return _runner
