"""Wall-clock budget for one investigation. Nodes check it before they start; a run never hangs forever."""

import time
from contextvars import ContextVar

DEADLINE: ContextVar[float | None] = ContextVar("investigation_deadline", default=None)


class InvestigationTimeout(Exception):
    """The investigation used up its time budget."""


def start(seconds: float):
    return DEADLINE.set(time.monotonic() + seconds if seconds > 0 else None)


def stop(token) -> None:
    DEADLINE.reset(token)


def check() -> None:
    deadline = DEADLINE.get()
    if deadline is not None and time.monotonic() > deadline:
        raise InvestigationTimeout("investigation time budget exhausted")
