from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from core.config import settings

# Fail fast: a blocked or unreachable database must raise within seconds, not hang startup silently.
CONNECT_TIMEOUT_SECONDS = 5
engine = create_engine(
    settings.database_url,
    pool_pre_ping=True,
    connect_args={"connect_timeout": CONNECT_TIMEOUT_SECONDS},
)
SessionLocal = sessionmaker(engine, expire_on_commit=False)
