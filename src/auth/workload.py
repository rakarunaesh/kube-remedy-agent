"""SPIFFE through the SPIRE Workload API (a socket the pod already has), with no files and no sidecar.

Callers fetch a JWT-SVID for the audience of the service they call. Servers hand the incoming token to
SPIRE to validate (signature, audience, expiry, against the live trust bundle), then we apply our own
trust-domain check and use the SPIFFE ID as the identity the gateway policy is keyed by. Everything
fails closed: any error means no token or no identity.
"""

import logging
import threading
from collections.abc import Callable
from typing import Any

from auth.spiffe import parse_spiffe_id

log = logging.getLogger("kubeops.spiffe")


class WorkloadApi:
    """Thin wrapper over spiffe.WorkloadApiClient. `client` is injectable for tests."""

    def __init__(self, socket_path: str | None = None, client: Any = None) -> None:
        self._socket, self._client = socket_path, client
        self._lock = threading.Lock()

    def _c(self) -> Any:
        with self._lock:
            if self._client is None:
                from spiffe import WorkloadApiClient  # imported late: only needed in spiffe mode

                self._client = WorkloadApiClient(self._socket)  # None -> SPIFFE_ENDPOINT_SOCKET
            return self._client

    def token_provider(self, audience: str) -> Callable[[], str | None]:
        """A callable returning a fresh JWT-SVID for `audience` (SPIRE caches and rotates them)."""

        def provide() -> str | None:
            try:
                return str(self._c().fetch_jwt_svid({audience}).token)
            except Exception as e:  # noqa: BLE001
                log.error(
                    "could not fetch a JWT-SVID for %s: %s: %s", audience, type(e).__name__, e
                )
                return None

        return provide

    def validate(self, token: str, audience: str) -> str | None:
        """The SPIFFE ID of a token SPIRE accepts for `audience`, else None."""
        try:
            return str(self._c().validate_jwt_svid(token, audience).spiffe_id)
        except Exception as e:  # noqa: BLE001
            log.warning("SPIRE refused a token: %s", type(e).__name__)
            return None


class SpiffeWorkloadAuth:
    """Authenticator: bearer token -> verified SPIFFE ID, validated by the local SPIRE agent."""

    def __init__(self, trust_domain: str, audience: str, api: WorkloadApi) -> None:
        self._td, self._aud, self._api = trust_domain.lower(), audience, api

    def authenticate(self, token: str | None) -> str | None:
        if not token:
            return None
        sid = self._api.validate(token, self._aud)
        parsed = parse_spiffe_id(sid)
        if parsed is None or parsed[0] != self._td:
            return None
        return sid
