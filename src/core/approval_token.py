"""Short-lived proof, signed with a secret shared only by the agent and the executor, that the
agent's graph reached `execute` for exactly this action. The executor refuses anything else."""

import hashlib
import hmac
import time


def _mac(secret: str, action_hash: str, issued_at: int, nonce: str) -> str:
    msg = f"{action_hash}.{issued_at}.{nonce}".encode()
    return hmac.new(secret.encode(), msg, hashlib.sha256).hexdigest()


def sign(secret: str, action_hash: str, nonce: str, now: float | None = None) -> dict[str, str]:
    issued = int(now if now is not None else time.time())
    return {
        "issued_at": str(issued),
        "nonce": nonce,
        "approval_token": _mac(secret, action_hash, issued, nonce),
    }


class NonceCache:
    """Replay protection: each signed approval can be used once (bounded memory)."""

    def __init__(self, limit: int = 4096) -> None:
        self._seen: dict[str, None] = {}
        self._limit = limit

    def use(self, nonce: str) -> bool:
        if nonce in self._seen:
            return False
        if len(self._seen) >= self._limit:
            self._seen.pop(next(iter(self._seen)))
        self._seen[nonce] = None
        return True


def verify(
    secret: str,
    action_hash: str,
    issued_at: str,
    nonce: str,
    token: str,
    max_age: int = 300,
    now: float | None = None,
) -> str | None:
    """Return None if valid, otherwise the reason."""
    try:
        issued = int(issued_at)
    except ValueError:
        return "bad issued_at"
    current = now if now is not None else time.time()
    if not (-30 <= current - issued <= max_age):
        return "approval token expired"
    if not hmac.compare_digest(_mac(secret, action_hash, issued, nonce), token):
        return "bad approval token"
    return None
