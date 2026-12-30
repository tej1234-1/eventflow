from datetime import datetime, timezone
from sqlalchemy import create_engine, event, inspect
from sqlalchemy.orm import DeclarativeBase, sessionmaker
from eventflow.config import settings

def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)

class Base(DeclarativeBase):
    pass

def build_engine(url: str):
    if url.startswith("postgresql://"):
        url = url.replace("postgresql://", "postgresql+psycopg://", 1)
    is_sqlite = url.startswith("sqlite")
    kw = {"connect_args": {"check_same_thread": False, "timeout": 20}} if is_sqlite else {
        "pool_pre_ping": True, "pool_size": 3, "max_overflow": 2, "pool_recycle": 300,
        "connect_args": {"connect_timeout": 10},
    }
    eng = create_engine(url, **kw)
    if is_sqlite:
        @event.listens_for(eng, "connect")
        def pragmas(conn, _):
            cursor = conn.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.close()
    return eng

engine = build_engine(settings().database_url)
if settings().app_env == "cloud":
    # Schema-qualified SQL prevents accidental access to other applications' tables.
    engine = engine.execution_options(schema_translate_map={None: settings().database_schema})
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
def get_db():
    with SessionLocal() as db:
        yield db

def init_db():
    from eventflow import models  # noqa: F401
    if settings().app_env == "cloud" and not inspect(engine).has_schema(settings().database_schema):
        raise RuntimeError("Provision the dedicated eventflow schema before starting cloud mode")
    Base.metadata.create_all(engine)
