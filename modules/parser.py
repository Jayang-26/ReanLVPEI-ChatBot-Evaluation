"""Transcript parser for TXT / DOCX / CSV / XLSX uploads.

Captures, for every conversation:
  * session ID  (file header line, CSV column, or - as a last resort - the file name)
  * per-message timestamp, turn number, speaker, reply-to and message type

Public API
  parse_conversations(filename, raw_bytes) -> list[dict]   # one dict per session found in the file
        {"session_id", "session_source" ("file"|"column"|"filename"), "messages": [...]}
  parse_upload(filename, raw_bytes)        -> (session_id, messages)   # first conversation only (old signature)
  patient_only(messages)                   -> patient messages only
Message dict keys: turn_number, speaker ("PATIENT"|"BOT"), message_text,
                   timestamp_text, reply_to, message_type
"""
import io
import os
import re

import pandas as pd

BOT_NAMES = {"bot", "chatbot", "assistant", "ai", "rean", "reanbot", "system", "agent", "model"}
PATIENT_NAMES = {"patient", "user", "human", "pt", "customer", "caller", "participant", "me"}


def norm_speaker(s):
    k = re.sub(r"[^a-z]", "", str(s).lower())
    if k in BOT_NAMES:
        return "BOT"
    if k in PATIENT_NAMES:
        return "PATIENT"
    return None


# ------------------------------------------------------------------ text lines
_TS = [
    re.compile(r"^\[(?P<t>[^\]]*\d{1,2}:\d{2}[^\]]*)\]\s*[-–|,:]?\s*"),
    re.compile(r"^(?P<t>\d{4}-\d{2}-\d{2}[T ]\d{1,2}:\d{2}(?::\d{2})?(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?)\s*[-–|,]?\s*"),
    re.compile(r"^(?P<t>\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4},?\s+\d{1,2}:\d{2}(?::\d{2})?\s*(?:[APap]\.?[Mm]\.?)?)\s*[-–|]\s*"),
    re.compile(r"^(?P<t>\d{1,2}:\d{2}(?::\d{2})?\s*(?:[APap][Mm])?)\s*[-–|]\s*"),
]
_TURN = re.compile(r"^(?:turn|t|msg|message)\s*#?\s*(?P<n>\d+)\s*[:.)\-–|]\s*", re.I)
_NUM = re.compile(r"^(?P<n>\d{1,4})\s*[.)]\s+")
_SPEAKER = re.compile(r"^\[?(?P<sp>[A-Za-z][A-Za-z ]{0,20}?)\]?\s*(?:\((?P<meta>[^)]*)\))?\s*[:：]\s*(?P<msg>.*)$")
_SESSION = re.compile(r"^\s*(?:session[\s_-]*id|session|conversation[\s_-]*id|chat[\s_-]*id|thread[\s_-]*id)\s*[:=#]\s*(?P<sid>\S.*?)\s*$", re.I)
_REPLY = re.compile(r"(?:reply[\s_-]*to|in[\s_-]*reply[\s_-]*to)\s*[:=#]?\s*(?:turn\s*)?#?\s*(?P<r>[\w\-]+)", re.I)
_LOOKS_TS = re.compile(r"\d{1,2}:\d{2}|\d{4}-\d{2}-\d{2}|\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}")


def _peel(line):
    """Strip timestamp / turn prefixes in any order. Returns (rest, timestamp, turn)."""
    rest, ts, turn = line.strip(), None, None
    for _ in range(4):
        changed = False
        for rx in _TS:
            m = rx.match(rest)
            if m and ts is None:
                ts, rest, changed = m.group("t").strip(), rest[m.end():], True
                break
        if not changed:
            m = _TURN.match(rest) or _NUM.match(rest)
            if m and turn is None:
                turn, rest, changed = int(m.group("n")), rest[m.end():], True
        if not changed:
            break
    return rest, ts, turn


def _parse_text(text):
    """Returns (header_session_id, messages)."""
    sid, msgs = None, []
    for raw in text.splitlines():
        if not raw.strip():
            continue
        rest, ts, turn = _peel(raw)
        m = _SPEAKER.match(rest)
        sp = norm_speaker(m.group("sp")) if m else None
        if sp:
            meta = m.group("meta") or ""
            reply = None
            if meta:
                mr = _REPLY.search(meta)
                if mr:
                    reply = mr.group("r")
                elif ts is None and _LOOKS_TS.search(meta):
                    ts = meta.strip()
            body = m.group("msg").strip()
            msgs.append(dict(turn_number=turn or len(msgs) + 1, speaker=sp, message_text=body,
                             timestamp_text=ts, reply_to=reply, message_type="text"))
            continue
        ms = _SESSION.match(raw)
        if ms and not msgs:
            sid = ms.group("sid").strip().strip("\"'")
            continue
        if msgs:  # continuation of previous message
            msgs[-1]["message_text"] += "\n" + raw.strip()
    # sequential turn numbers if the file had none / duplicates
    nums = [m["turn_number"] for m in msgs]
    if len(set(nums)) != len(nums):
        for i, m in enumerate(msgs, 1):
            m["turn_number"] = i
    return sid, msgs


# ------------------------------------------------------------------ tables (CSV / DOCX tables)
def _key(c):
    return re.sub(r"[^a-z0-9]", "", str(c).lower())


_COLS = {
    "session": {"sessionid", "session", "conversationid", "chatid", "threadid", "sid"},
    "speaker": {"speaker", "sender", "role", "from", "author", "party"},
    "message": {"message", "messagetext", "text", "content", "body", "utterance", "msg"},
    "timestamp": {"timestamp", "time", "datetime", "date", "createdat", "sentat", "ts", "timestamptext"},
    "turn": {"turn", "turnnumber", "turnno", "seq", "sequence", "index", "messageno"},
    "reply": {"replyto", "inreplyto", "reply", "parent", "parentid"},
    "type": {"messagetype", "type", "channel", "mode"},
}


def _map_columns(columns):
    out = {}
    for c in columns:
        k = _key(c)
        for field, names in _COLS.items():
            if k in names and field not in out:
                out[field] = c
    return out


def _clean(v):
    v = "" if v is None else str(v).strip()
    return None if v.lower() in ("", "nan", "none", "nat") else v


def _parse_table(df):
    """DataFrame -> list of (session_id|None, messages)."""
    df = df.copy()
    df.columns = [str(c).strip() for c in df.columns]
    cm = _map_columns(df.columns)
    if "message" not in cm:
        raise ValueError("Could not find a message column. Columns seen: " + ", ".join(df.columns))
    groups, order = {}, []
    for _, r in df.iterrows():
        text = _clean(r[cm["message"]])
        if not text:
            continue
        sid = _clean(r[cm["session"]]) if "session" in cm else None
        if sid not in groups:
            groups[sid] = []
            order.append(sid)
        raw_sp = _clean(r[cm["speaker"]]) if "speaker" in cm else None
        sp = norm_speaker(raw_sp) if raw_sp else None
        sp = sp or (raw_sp.upper() if raw_sp else "UNKNOWN")
        turn = _clean(r[cm["turn"]]) if "turn" in cm else None
        try:
            turn = int(float(turn)) if turn else None
        except ValueError:
            turn = None
        groups[sid].append(dict(
            turn_number=turn or len(groups[sid]) + 1, speaker=sp, message_text=text,
            timestamp_text=_clean(r[cm["timestamp"]]) if "timestamp" in cm else None,
            reply_to=_clean(r[cm["reply"]]) if "reply" in cm else None,
            message_type=(_clean(r[cm["type"]]) if "type" in cm else None) or "text"))
    return [(sid, groups[sid]) for sid in order]


# ------------------------------------------------------------------ file readers
def _decode(raw):
    for enc in ("utf-8-sig", "utf-16", "cp1252", "latin-1"):
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, UnicodeError):
            continue
    return raw.decode("utf-8", errors="replace")


def parse_conversations(filename, raw):
    stem = os.path.splitext(os.path.basename(filename))[0]
    ext = os.path.splitext(filename)[1].lower()
    found = []  # list of (sid, msgs, source)

    if ext == ".csv":
        df = pd.read_csv(io.StringIO(_decode(raw)), dtype=str, keep_default_na=False)
        for sid, msgs in _parse_table(df):
            found.append((sid, msgs, "column" if sid else None))
    elif ext in (".xlsx", ".xlsm"):
        # Every non-empty worksheet is treated as a transcript table.
        book = pd.read_excel(io.BytesIO(raw), sheet_name=None, dtype=str)
        for sheet_name, df in book.items():
            if df is None or df.empty:
                continue
            try:
                for sid, msgs in _parse_table(df):
                    found.append((sid, msgs, "column" if sid else None))
            except ValueError:
                # Ignore sheets that are not transcript tables; report if no valid sheet remains.
                continue
    elif ext == ".docx":
        from docx import Document
        doc = Document(io.BytesIO(raw))
        sid, msgs = _parse_text("\n".join(p.text for p in doc.paragraphs))
        if msgs:
            found.append((sid, msgs, "file" if sid else None))
        else:
            for t in doc.tables:
                if len(t.rows) < 2:
                    continue
                head = [c.text.strip() for c in t.rows[0].cells]
                body = [[c.text.strip() for c in r.cells] for r in t.rows[1:]]
                try:
                    for s, m in _parse_table(pd.DataFrame(body, columns=head)):
                        found.append((s or sid, m, "column" if s else ("file" if sid else None)))
                except ValueError:
                    continue
    elif ext == ".txt":
        sid, msgs = _parse_text(_decode(raw))
        if msgs:
            found.append((sid, msgs, "file" if sid else None))
    else:
        raise ValueError(f"Unsupported file type: {ext}")

    if not found:
        raise ValueError("No messages found. Expected lines like “[2025-01-31 10:32] PATIENT: …” / “BOT: …”, "
                         "or a CSV with a message column.")
    out = []
    for i, (sid, msgs, src) in enumerate(found):
        if not sid:
            sid = stem if len(found) == 1 else f"{stem}-{i + 1}"
            src = "filename"
        out.append(dict(session_id=sid, session_source=src, messages=msgs))
    return out


def parse_upload(filename, raw):
    c = parse_conversations(filename, raw)[0]
    return c["session_id"], c["messages"]


def patient_only(messages):
    return [m for m in messages if m.get("speaker") == "PATIENT"]
