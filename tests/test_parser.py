from pathlib import Path
from modules.parser import parse_conversations, parse_upload, patient_only

DATA = Path(__file__).resolve().parent.parent / "sample_data"


def test_txt_session_and_timestamps():
    sid, msgs = parse_upload("s.txt", (DATA / "sample_conversation.txt").read_bytes())
    assert sid == "DEMO-0001"
    assert len(msgs) == 7 and msgs[0]["speaker"] == "BOT"
    assert all(m["timestamp_text"] for m in msgs)
    assert len(patient_only(msgs)) == 3


def test_csv_split_by_session():
    convs = parse_conversations("c.csv", (DATA / "sample_conversations.csv").read_bytes())
    assert [c["session_id"] for c in convs] == ["DEMO-0002", "DEMO-0003"]
    assert convs[0]["messages"][1]["reply_to"] == "1"


def test_filename_fallback_and_continuation():
    c = parse_conversations("chat_77.txt", b"PATIENT: my eye\nis red\nBOT: ok\n")[0]
    assert c["session_id"] == "chat_77" and c["session_source"] == "filename"
    assert c["messages"][0]["message_text"] == "my eye\nis red"


def test_no_messages_raises():
    import pytest
    with pytest.raises(ValueError):
        parse_conversations("x.txt", b"just prose")


def test_xlsx_multiple_sheets():
    import io
    import pandas as pd
    from modules.parser import parse_conversations
    b = io.BytesIO()
    with pd.ExcelWriter(b, engine="openpyxl") as w:
        pd.DataFrame([
            {"session_id":"X-1","speaker":"PATIENT","message":"watering"},
            {"session_id":"X-1","speaker":"BOT","message":"Is it constant?"},
        ]).to_excel(w, sheet_name="Patient 1", index=False)
        pd.DataFrame([
            {"session_id":"X-2","speaker":"PATIENT","message":"redness"},
            {"session_id":"X-2","speaker":"BOT","message":"Any pain?"},
        ]).to_excel(w, sheet_name="Patient 2", index=False)
    result = parse_conversations("batch.xlsx", b.getvalue())
    assert [x["session_id"] for x in result] == ["X-1", "X-2"]
    assert len(result[0]["messages"]) == 2
