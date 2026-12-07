"""The identity of the caller of the current request, set by the auth middleware."""

from contextvars import ContextVar

current_identity: ContextVar[str | None] = ContextVar("current_identity", default=None)
