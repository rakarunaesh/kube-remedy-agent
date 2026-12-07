from collections.abc import Iterator
from contextlib import contextmanager

from langgraph.checkpoint.postgres import PostgresSaver

from core.config import settings


def with_connect_timeout(conn: str, seconds: int = 5) -> str:
    """Add connect_timeout to a libpq URL unless it already has one."""
    if "connect_timeout=" in conn:
        return conn
    return f"{conn}{'&' if '?' in conn else '?'}connect_timeout={seconds}"


@contextmanager
def postgres_saver(url: str | None = None) -> Iterator[PostgresSaver]:
    """Checkpointer backed by the same Postgres as everything else."""
    conn = with_connect_timeout(
        (url or settings.database_url).replace("postgresql+psycopg://", "postgresql://")
    )
    with PostgresSaver.from_conn_string(conn) as saver:
        saver.setup()  # creates the checkpoint tables if missing
        yield saver
