import socket
import time

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import OperationalError

from core.db import CONNECT_TIMEOUT_SECONDS
from core.graph.checkpoint import with_connect_timeout


def test_timeout_is_added_once():
    assert (
        with_connect_timeout("postgresql://u:p@h/db") == "postgresql://u:p@h/db?connect_timeout=5"
    )
    assert with_connect_timeout("postgresql://u:p@h/db?sslmode=require").endswith(
        "?sslmode=require&connect_timeout=5"
    )
    already = "postgresql://u:p@h/db?connect_timeout=2"
    assert with_connect_timeout(already) == already


def test_a_blackholed_database_fails_within_seconds_not_forever():
    # A listener that accepts the TCP connection and never answers imitates a NetworkPolicy
    # drop closely enough: the client must give up on its own.
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    port = srv.getsockname()[1]
    eng = create_engine(
        f"postgresql+psycopg://u:p@127.0.0.1:{port}/db",
        connect_args={"connect_timeout": 1},
    )
    t0 = time.monotonic()
    with pytest.raises(OperationalError), eng.connect() as c:
        c.execute(text("select 1"))
    srv.close()
    assert time.monotonic() - t0 < 10 and CONNECT_TIMEOUT_SECONDS <= 10
