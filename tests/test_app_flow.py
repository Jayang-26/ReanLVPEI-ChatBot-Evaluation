"""Smoke test: reviewer opens a case, completes the blinded reference step, then sees the full transcript."""
from pathlib import Path
import bcrypt
import pytest
from streamlit.testing.v1 import AppTest


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("SQLITE_PATH", str(tmp_path / "t.db"))
    monkeypatch.setenv("ADMIN_PASSWORD", "adminpass12345")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    from modules.db import get_engine, init_db, uid, now
    from sqlalchemy import text
    e = get_engine(); init_db(e)
    ids = {k: uid() for k in ("rev", "case", "asg", "rv")}
    with e.begin() as c:
        c.execute(text("INSERT INTO users VALUES(:i,'r@x.org','Rev','reviewer',:p,1,:n)"),
                  dict(i=ids["rev"], p=bcrypt.hashpw(b"x", bcrypt.gensalt()).decode(), n=now()))
        c.execute(text("INSERT INTO cases(id,case_code,session_id,language,procedure,postoperative_phase,conversation_number,created_at)"
                       " VALUES(:i,'REAN-1','S-1','English','PKP','Phase I','First conversation',:n)"), dict(i=ids["case"], n=now()))
        for k, (sp, t) in enumerate([("PATIENT", "red eye"), ("BOT", "painful?")], 1):
            c.execute(text("INSERT INTO messages VALUES(:i,:c,:k,:s,:t,:ts,NULL,'text')"),
                      dict(i=uid(), c=ids["case"], k=k, s=sp, t=t, ts=f"2025-01-01 10:0{k}"))
        c.execute(text("INSERT INTO assignments VALUES(:i,:c,:r,'assigned',:n)"), dict(i=ids["asg"], c=ids["case"], r=ids["rev"], n=now()))
        c.execute(text("INSERT INTO reviews(id,assignment_id,status,created_at) VALUES(:i,:a,'not_started',:n)"),
                  dict(i=ids["rv"], a=ids["asg"], n=now()))
    return ids


def test_blinded_then_unlocked(env):
    at = AppTest.from_file(str(Path(__file__).resolve().parent.parent / "app.py"), default_timeout=60)
    at.session_state["user"] = {"id": env["rev"], "email": "r@x.org", "name": "Rev", "role": "reviewer"}
    at.run(); assert not at.exception
    assert len(at.chat_message) == 1          # patient message only
    rid = env["rv"]
    [b for b in at.button if b.label.startswith("Save & continue")][0].click(); at.run()
    at.text_input(key=f"r_cl_{rid}").set_value("Dr A"); at.text_input(key=f"r_ch_{rid}").set_value("Red eye")
    at.radio(key=f"r_di_{rid}").set_value("Escalate"); at.radio(key=f"r_ac_{rid}").set_value("Emergency now")
    at.radio(key=f"r_cr_{rid}").set_value("Yes")
    [b for b in at.button if b.label.startswith("Save and lock")][0].click(); at.run()
    assert not at.exception and len(at.chat_message) == 2   # chatbot reply now visible
