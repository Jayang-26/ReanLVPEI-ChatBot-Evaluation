"""Database helpers. SQLite by default; set DATABASE_URL for PostgreSQL etc."""
import os, uuid
from datetime import datetime, timezone
from pathlib import Path
from sqlalchemy import create_engine, text, inspect

SCHEMA = Path(__file__).resolve().parent.parent / "database" / "schema.sql"


def get_engine():
    url = os.getenv("DATABASE_URL")
    if not url:
        path = Path(os.getenv("SQLITE_PATH", Path(__file__).resolve().parent.parent / "database" / "rean.db"))
        path.parent.mkdir(parents=True, exist_ok=True)
        url = f"sqlite:///{path}"
    return create_engine(url, pool_pre_ping=True)


def init_db(engine):
    with engine.begin() as c:
        for stmt in SCHEMA.read_text().split(";"):
            if stmt.strip():
                c.execute(text(stmt))
        # Additive migration for databases created by earlier portal versions.
        cols = {x["name"] for x in inspect(engine).get_columns("cases")}
        if "is_demo" not in cols:
            c.execute(text("ALTER TABLE cases ADD COLUMN is_demo INTEGER NOT NULL DEFAULT 0"))


def uid(): return uuid.uuid4().hex
def now(): return datetime.now(timezone.utc).isoformat(timespec="seconds")


def rows(engine, sql, params=None):
    with engine.connect() as c:
        return [dict(r._mapping) for r in c.execute(text(sql), params or {})]


def one(engine, sql, params=None):
    r = rows(engine, sql, params)
    return r[0] if r else None


def audit(engine, user_id, action, entity_type, entity_id, detail=None):
    with engine.begin() as c:
        c.execute(text("""INSERT INTO audit_log(id,user_id,action,entity_type,entity_id,detail,created_at)
                       VALUES(:id,:u,:a,:t,:e,:d,:n)"""),
                  dict(id=uid(), u=user_id, a=action, t=entity_type, e=str(entity_id), d=detail, n=now()))
