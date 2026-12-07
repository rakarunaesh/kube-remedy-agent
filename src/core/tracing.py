"""Optional Langfuse tracing through LiteLLM's OpenTelemetry callback.

NOT verified against a live Langfuse server yet: check that traces appear after the first
real LLM call and adjust here if the callback name or env vars differ for your versions.
"""

import logging
import os

from core.config import settings

log = logging.getLogger("copilot.tracing")


def setup_tracing() -> bool:
    if not (settings.langfuse_public_key and settings.langfuse_secret_key):
        return False
    os.environ["LANGFUSE_PUBLIC_KEY"] = settings.langfuse_public_key
    os.environ["LANGFUSE_SECRET_KEY"] = settings.langfuse_secret_key
    os.environ["LANGFUSE_OTEL_HOST"] = settings.langfuse_host
    try:
        import litellm

        litellm.callbacks = ["langfuse_otel"]
    except Exception:
        log.exception("could not enable Langfuse tracing")
        return False
    log.info("Langfuse tracing enabled -> %s", settings.langfuse_host)
    return True
