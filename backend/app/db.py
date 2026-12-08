"""Database engine with automatic failover to the Neon backup database."""
import logging
from contextlib import contextmanager

from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from . import config

log = logging.getLogger("flightdeck.db")


def _make_engine(url: str):
    return create_engine(url, pool_pre_ping=True, pool_size=5, max_overflow=5,
                         connect_args={"connect_timeout": 5})


def _pick_engine():
    primary = _make_engine(config.DATABASE_URL)
    try:
        with primary.connect() as c:
            c.execute(text("select 1"))
        log.info("Using primary database")
        return primary, "primary"
    except Exception as exc:  # pragma: no cover - only when primary is down
        if not config.BACKUP_DATABASE_URL:
            log.error("Primary database unreachable and no backup configured: %s", exc)
            return primary, "primary (unreachable)"
        log.warning("Primary database unreachable (%s); switching to Neon backup", exc)
        return _make_engine(config.BACKUP_DATABASE_URL), "neon-backup"


engine, ACTIVE_DB = _pick_engine()
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


@contextmanager
def session_scope():
    s = SessionLocal()
    try:
        yield s
        s.commit()
    except Exception:
        s.rollback()
        raise
    finally:
        s.close()


def fetch_all(sql: str, params: dict) -> list[dict]:
    """Run an APPROVED, parameterized SQL statement (never AI-generated)."""
    with engine.connect() as c:
        rows = c.execute(text(sql), params).mappings().all()
        return [dict(r) for r in rows]
