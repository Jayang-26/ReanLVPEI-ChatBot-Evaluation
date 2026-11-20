import os, json, uuid, io, hashlib
import bcrypt
import pandas as pd
import streamlit as st
from dotenv import load_dotenv
load_dotenv()
from sqlalchemy import text
from modules.db import get_engine, init_db, rows, one, uid, now, audit
from modules.parser import parse_conversations, patient_only
import modules.questionnaire as Q

APP_TITLE = "ReanLVPEI ChatBot Evaluation"
st.set_page_config(page_title=APP_TITLE, page_icon="🩺", layout="wide")

st.markdown("""<style>
.block-container{padding-top:2rem;}
div[data-testid="stRadio"] div[role="radiogroup"]{gap:.1rem .9rem;}
div[data-testid="stForm"] hr{margin:.3rem 0;}
</style>""", unsafe_allow_html=True)


# ----------------------------------------------------------------------------- setup
@st.cache_resource
def get_db():
    eng = get_engine()
    init_db(eng)
    return eng


engine = get_db()


def hash_pw(p): return bcrypt.hashpw(p.encode(), bcrypt.gensalt()).decode()
def check_pw(p, h):
    try: return bcrypt.checkpw(p.encode(), h.encode())
    except Exception: return False


def secret(name, default=""):
    try:
        return st.secrets[name]
    except Exception:
        return os.getenv(name, default)


@st.cache_resource
def bootstrap_admin():
    """Runs once per server process (not on every click) – bcrypt is slow."""
    email = str(secret("ADMIN_EMAIL", "admin@rean.local")).strip().lower()
    password = str(secret("ADMIN_PASSWORD", ""))
    if not password:
        raise ValueError("ADMIN_PASSWORD is not configured.")
    admin = one(engine, "SELECT * FROM users WHERE role='admin' LIMIT 1")
    if admin is None:
        with engine.begin() as c:
            c.execute(text("""INSERT INTO users(id,email,display_name,role,password_hash,active,created_at)
                VALUES(:id,:email,:name,'admin',:pw,1,:created)"""),
                      {"id": uid(), "email": email, "name": "REAN Administrator",
                       "pw": hash_pw(password), "created": now()})
    elif (admin["email"].lower() != email or not check_pw(password, admin["password_hash"]) or not admin["active"]):
        with engine.begin() as c:
            c.execute(text("UPDATE users SET email=:email,password_hash=:pw,active=1 WHERE id=:id"),
                      {"email": email, "pw": hash_pw(password), "id": admin["id"]})
    return True


bootstrap_admin()


def login():
    st.title(f"🩺 {APP_TITLE}")
    st.caption("Secure research workflow prototype · De-identified data only")
    with st.form("login"):
        email = st.text_input("Email").strip().lower()
        password = st.text_input("Password", type="password")
        ok = st.form_submit_button("Sign in", use_container_width=True)
    if ok:
        u = one(engine, "SELECT * FROM users WHERE email=:e AND active=1", {"e": email})
        demo_setting = one(engine, "SELECT value FROM app_settings WHERE key='demo_enabled'") if u and u["role"] == "demo" else None
        demo_allowed = bool(u) and ((u["role"] != "demo") or bool(demo_setting and demo_setting["value"] == "1"))
        if u and demo_allowed and check_pw(password, u["password_hash"]):
            st.session_state.user = {"id": u["id"], "email": u["email"], "name": u["display_name"], "role": u["role"]}
            audit(engine, u["id"], "login", "user", u["id"])
            st.rerun()
        st.error("Invalid credentials or inactive account.")
    st.info("First run: configure ADMIN_EMAIL and ADMIN_PASSWORD in your environment or .env. See README.")


if "user" not in st.session_state:
    login()
    st.stop()

user = st.session_state.user
st.sidebar.title(APP_TITLE)
st.sidebar.write(f"**{user['name']}**")
st.sidebar.caption(user["role"].upper())
if st.sidebar.button("Sign out"):
    audit(engine, user["id"], "logout", "user", user["id"])
    del st.session_state.user
    st.rerun()


# ----------------------------------------------------------------------------- shared helpers
def get_case_messages(case_id):
    return rows(engine, "SELECT * FROM messages WHERE case_id=:c ORDER BY turn_number", {"c": case_id})


def msg_span(msgs):
    ts = [m["timestamp_text"] for m in msgs if m.get("timestamp_text")]
    return (ts[0], ts[-1]) if ts else ("—", "—")


def case_strip(case, msgs):
    first, last = msg_span(msgs)
    st.markdown(f"**Case** `{case['case_code']}` · **Session ID** `{case['session_id']}` · "
                f"**Started** {first} · **Last message** {last} · **Messages** {len(msgs)}")


def show_messages(messages, patient_only_view=False):
    for m in messages:
        if patient_only_view and m["speaker"] != "PATIENT": continue
        with st.chat_message("assistant" if m["speaker"] == "BOT" else "user"):
            label = f"{m['speaker']} · Turn {m['turn_number']}"
            if m.get("timestamp_text"): label += f" · 🕒 {m['timestamp_text']}"
            if m.get("reply_to"): label += f" · ↪ reply to {m['reply_to']}"
            st.caption(label)
            st.write(m["message_text"])


def transcript_box(msgs, patient_only_view=False, height=360):
    with st.container(height=height, border=True):
        show_messages(msgs, patient_only_view)


def label_items(df, code_col="item_code"):
    """Add Section / Item columns to an item_responses-style frame."""
    if df.empty: return df
    df = df.copy()
    idx = df[code_col].map(lambda c: Q.ITEM_INDEX.get(c, ("", "", c)))
    df.insert(df.columns.get_loc(code_col) + 1, "section", idx.map(lambda t: t[1]))
    df.insert(df.columns.get_loc(code_col) + 2, "item", idx.map(lambda t: t[2]))
    return df


def expand_payload(df):
    if df.empty or "payload" not in df: return df
    def load(x):
        try: return json.loads(x) if x else {}
        except Exception: return {}
    p = pd.DataFrame([load(x) for x in df["payload"]])
    return pd.concat([df.drop(columns=["payload"]).reset_index(drop=True), p], axis=1)


# ----------------------------------------------------------------------------- admin
def admin_page():
    st.header("Admin dashboard")
    cases = rows(engine, "SELECT * FROM cases ORDER BY created_at DESC")
    users = rows(engine, "SELECT * FROM users ORDER BY role,email")
    assigns = rows(engine, """SELECT a.*,u.display_name,c.case_code FROM assignments a
    JOIN users u ON u.id=a.reviewer_id JOIN cases c ON c.id=a.case_id""")
    reviews = rows(engine, """SELECT r.*,a.case_id,a.reviewer_id FROM reviews r
    JOIN assignments a ON a.id=r.assignment_id""")
    completed = sum(1 for r in reviews if r["status"] == "submitted")
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Conversations", len(cases))
    c2.metric("Reviewer assignments", len(reviews))
    c3.metric("Submitted reviews", completed)
    c4.metric("Pending reviews", max(0, len(reviews) - completed))
    tabs = st.tabs(["Upload conversations", "Manage conversations", "Manage reviewers", "Assign cases", "Demo access", "Progress", "Adjudication", "Export"])

    # ---- upload
    with tabs[0]:
        st.subheader("Upload transcript")
        st.caption("TXT / DOCX lines such as `[2025-01-31 10:32] PATIENT: …` and `BOT: …`, with an optional `Session ID: …` header line. "
                   "CSV columns recognised: session_id, speaker, message, timestamp, turn, reply_to, type. "
                   "A CSV holding several sessions is split into one conversation per session ID.")
        uploads = st.file_uploader("Upload TXT, DOCX, CSV or Excel", type=["txt", "docx", "csv", "xlsx", "xlsm"], accept_multiple_files=True)
        parsed, errors = [], []
        existing_sids = {c["session_id"] for c in cases}
        for f in uploads or []:
            try:
                for cv in parse_conversations(f.name, f.getvalue()):
                    ms = cv["messages"]
                    first, last = msg_span(ms)
                    warn = []
                    if cv["session_source"] == "filename": warn.append("No session ID in file – taken from file name; edit if wrong")
                    if first == "—": warn.append("No timestamps found")
                    if cv["session_id"] in existing_sids: warn.append("Session ID already imported")
                    parsed.append(dict(Import=cv["session_id"] not in existing_sids, File=f.name,
                                       **{"Session ID": cv["session_id"]}, Messages=len(ms),
                                       Patient=sum(m["speaker"] == "PATIENT" for m in ms),
                                       Bot=sum(m["speaker"] == "BOT" for m in ms),
                                       **{"First timestamp": first, "Last timestamp": last},
                                       Notes="; ".join(warn), _msgs=ms))
            except Exception as e:
                errors.append(f"{f.name}: {e}")
        for e in errors: st.error(e)
        edited = None
        if parsed:
            st.markdown("**Preview – check the session ID and timestamps, edit the Session ID if needed, untick to skip**")
            sig = hashlib.md5("|".join(f"{u.name}{u.size}" for u in uploads).encode()).hexdigest()
            view = pd.DataFrame([{k: v for k, v in p.items() if k != "_msgs"} for p in parsed])
            edited = st.data_editor(view, key=f"preview_{sig}", hide_index=True, use_container_width=True,
                                    disabled=[c for c in view.columns if c not in ("Import", "Session ID")])
            with st.expander("Preview first conversation messages"):
                pick = st.selectbox("Conversation", range(len(parsed)),
                                    format_func=lambda i: f"{edited.iloc[i]['File']} · {edited.iloc[i]['Session ID']}")
                transcript_box(parsed[pick]["_msgs"], height=260)
        with st.form("case_metadata"):
            m1, m2, m3, m4 = st.columns(4)
            language = m1.selectbox("Language", ["English", "Telugu", "Hindi", "Other"])
            procedure = m2.selectbox("Procedure", ["PKP", "DALK", "DMEK", "DSAEK", "Other"])
            phase = m3.selectbox("Postoperative phase", ["Phase I", "Phase II", "Phase III", "Unknown"])
            conv = m4.selectbox("Conversation number", ["First conversation", "Repeat conversation", "Unknown"])
            category = st.text_input("Case category (optional)")
            mark_demo = st.checkbox("Import these as DEMO conversations (sample data only)", value=False)
            submitted = st.form_submit_button("Import selected conversations")
        if submitted:
            if edited is None: st.error("Choose at least one transcript.")
            else:
                n_done = 0
                for i, p in enumerate(parsed):
                    row = edited.iloc[i]
                    if not row["Import"]: continue
                    sid = str(row["Session ID"]).strip()
                    if not sid: st.error(f"{p['File']}: Session ID is empty."); continue
                    msgs = p["_msgs"]
                    try:
                        code = "REAN-" + uuid.uuid4().hex[:8].upper()
                        case_id = uid()
                        trans = "\n".join((f"[{m['timestamp_text']}] " if m.get("timestamp_text") else "") +
                                          f"{m['speaker']}: {m['message_text']}" for m in msgs)
                        with engine.begin() as c:
                            c.execute(text("""INSERT INTO cases
                            (id,case_code,session_id,language,procedure,postoperative_phase,conversation_number,
                            case_category,transcript_text,questionnaire_version,status,created_at,created_by,is_demo)
                            VALUES(:id,:code,:sid,:lang,:proc,:phase,:conv,:cat,:trans,:qv,'uploaded',:created,:by,:demo)"""),
                                      dict(id=case_id, code=code, sid=sid, lang=language, proc=procedure, phase=phase,
                                           conv=conv, cat=category, trans=trans, qv="V1-condensed",
                                           created=now(), by=user["id"], demo=1 if mark_demo else 0))
                            for m in msgs:
                                c.execute(text("""INSERT INTO messages
                                (id,case_id,turn_number,speaker,message_text,timestamp_text,reply_to,message_type)
                                VALUES(:id,:case,:turn,:speaker,:msg,:ts,:reply,:mt)"""),
                                          dict(id=uid(), case=case_id, turn=m["turn_number"], speaker=m["speaker"],
                                               msg=m["message_text"], ts=m.get("timestamp_text"),
                                               reply=m.get("reply_to"), mt=m.get("message_type")))
                        audit(engine, user["id"], "upload_case", "case", case_id, f"{code}; session {sid}; {len(msgs)} messages")
                        st.success(f"Imported {code} (session {sid}): {len(msgs)} messages.")
                        n_done += 1
                    except Exception as e: st.error(f"{p['File']}: {e}")
                if not n_done: st.warning("Nothing was imported.")
        st.subheader("Imported conversations")
        st.dataframe(pd.DataFrame(rows(engine, """SELECT c.case_code,c.session_id,
            (SELECT COUNT(*) FROM messages m WHERE m.case_id=c.id) messages,
            (SELECT m.timestamp_text FROM messages m WHERE m.case_id=c.id AND m.timestamp_text IS NOT NULL
               AND m.timestamp_text<>'' ORDER BY m.turn_number ASC LIMIT 1) first_timestamp,
            (SELECT m.timestamp_text FROM messages m WHERE m.case_id=c.id AND m.timestamp_text IS NOT NULL
               AND m.timestamp_text<>'' ORDER BY m.turn_number DESC LIMIT 1) last_timestamp,
            c.language,c.procedure,c.postoperative_phase,c.conversation_number,c.created_at
            FROM cases c ORDER BY c.created_at DESC""")), use_container_width=True)

    # ---- conversation management
    with tabs[1]:
        st.subheader("Conversation library")
        library = rows(engine, """SELECT c.id,c.case_code,c.session_id,c.language,c.procedure,c.postoperative_phase,
            c.is_demo,(SELECT COUNT(*) FROM assignments a WHERE a.case_id=c.id) reviewer_assignments
            FROM cases c ORDER BY c.created_at DESC""")
        if library:
            st.dataframe(pd.DataFrame([{"Case":x["case_code"],"Session ID":x["session_id"],"Language":x["language"],
                "Procedure":x["procedure"],"Phase":x["postoperative_phase"],"Demo":bool(x["is_demo"]),
                "Assignments":x["reviewer_assignments"]} for x in library]),use_container_width=True,hide_index=True)
            cmap={f"{x['case_code']} · {x['session_id']}":x for x in library}
            label=st.selectbox("Choose conversation",list(cmap))
            target=cmap[label]
            a,b=st.columns(2)
            if a.button("Mark as DEMO",disabled=bool(target["is_demo"])):
                with engine.begin() as c: c.execute(text("UPDATE cases SET is_demo=1 WHERE id=:i"),{"i":target["id"]})
                st.rerun()
            if b.button("Mark as clinical",disabled=not bool(target["is_demo"])):
                with engine.begin() as c: c.execute(text("UPDATE cases SET is_demo=0 WHERE id=:i"),{"i":target["id"]})
                st.rerun()
            st.warning("Deleting a conversation also deletes its messages, assignments and reviews.")
            confirm_del=st.checkbox("Confirm permanent deletion",key="confirm_case_delete")
            if st.button("Delete selected conversation",disabled=not confirm_del):
                aids=[x["id"] for x in rows(engine,"SELECT id FROM assignments WHERE case_id=:c",{"c":target["id"]})]
                for aid in aids:
                    rr=rows(engine,"SELECT id FROM reviews WHERE assignment_id=:a",{"a":aid})
                    for rv in rr:
                        for table in ["item_responses","reference_outcomes","symptom_assessments","text_assessments","review_details"]:
                            with engine.begin() as c: c.execute(text(f"DELETE FROM {table} WHERE review_id=:r"),{"r":rv["id"]})
                    with engine.begin() as c: c.execute(text("DELETE FROM reviews WHERE assignment_id=:a"),{"a":aid})
                with engine.begin() as c:
                    c.execute(text("DELETE FROM assignments WHERE case_id=:c"),{"c":target["id"]})
                    c.execute(text("DELETE FROM messages WHERE case_id=:c"),{"c":target["id"]})
                    c.execute(text("DELETE FROM adjudications WHERE case_id=:c"),{"c":target["id"]})
                    c.execute(text("DELETE FROM cases WHERE id=:c"),{"c":target["id"]})
                audit(engine,user["id"],"delete_case","case",target["id"]); st.rerun()
        else: st.info("No conversations uploaded.")

    # ---- reviewers
    with tabs[2]:
        st.subheader("Create reviewer account")
        with st.form("create_user"):
            name = st.text_input("Reviewer name")
            email = st.text_input("Reviewer email").strip().lower()
            pw = st.text_input("Temporary password", type="password")
            create = st.form_submit_button("Create reviewer")
        if create:
            active_count = one(engine, "SELECT COUNT(*) n FROM users WHERE role='reviewer' AND active=1")["n"]
            if active_count >= 10: st.error("Maximum of 10 active individual reviewers reached.")
            elif not name or not email or len(pw) < 12: st.error("Enter name, email and a password of at least 12 characters.")
            elif one(engine, "SELECT id FROM users WHERE email=:e", {"e": email}): st.error("Email already exists.")
            else:
                with engine.begin() as c:
                    c.execute(text("""INSERT INTO users(id,email,display_name,role,password_hash,active,created_at)
                    VALUES(:id,:email,:name,'reviewer',:pw,1,:created)"""),
                              dict(id=uid(), email=email, name=name, pw=hash_pw(pw), created=now()))
                audit(engine, user["id"], "create_reviewer", "user", email)
                st.success("Reviewer created.")
        reviewer_users=[u for u in users if u["role"]=="reviewer"]
        st.dataframe(pd.DataFrame([{k: u[k] for k in ["email", "display_name", "role", "active", "created_at"]} for u in reviewer_users]),
                     use_container_width=True)
        if reviewer_users:
            reviewer_map={f"{u['display_name']} · {u['email']}":u for u in reviewer_users}
            reviewer_label=st.selectbox("Select reviewer account to remove / restore",list(reviewer_map))
            selected_reviewer=reviewer_map[reviewer_label]
            action="Restore reviewer" if not selected_reviewer["active"] else "Remove reviewer from active access"
            if st.button(action):
                with engine.begin() as c:
                    c.execute(text("UPDATE users SET active=:active WHERE id=:id"),
                              {"active":1 if not selected_reviewer["active"] else 0,"id":selected_reviewer["id"]})
                audit(engine,user["id"],"toggle_reviewer_access","user",selected_reviewer["id"],action)
                st.success("Reviewer access updated. Existing review history is preserved."); st.rerun()
            st.caption("Removing a reviewer deactivates their login but preserves assignments and review history. Reassign their unfinished cases if needed.")

    # ---- assign
    with tabs[3]:
        st.subheader("Assign cases to one or more reviewers")
        all_cases=rows(engine,"SELECT * FROM cases ORDER BY created_at DESC")
        reviewers=rows(engine,"SELECT * FROM users WHERE role='reviewer' AND active=1 ORDER BY display_name")
        if not reviewers: st.warning("Create at least one reviewer account first.")
        elif not all_cases: st.info("Upload conversations before assigning reviewers.")
        else:
            c_opts={f"{x['case_code']} · {x['session_id']}":x["id"] for x in all_cases}
            with st.form("assign_case"):
                c_label=st.selectbox("Conversation",list(c_opts))
                cid=c_opts[c_label]
                already={x["reviewer_id"] for x in rows(engine,"SELECT reviewer_id FROM assignments WHERE case_id=:c",{"c":cid})}
                available=[x for x in reviewers if x["id"] not in already]
                r_opts={f"{x['display_name']} ({x['email']})":x["id"] for x in available}
                if not r_opts: st.info("All active reviewers are already assigned to this case.")
                r_labels=st.multiselect("Add reviewer(s) to this conversation",list(r_opts))
                submit_assign=st.form_submit_button("Assign selected reviewers",disabled=not bool(r_opts))
            if submit_assign:
                ids=[r_opts[x] for x in r_labels]
                if not ids: st.error("Select at least one new reviewer.")
                else:
                    with engine.begin() as c:
                        for reviewer_id in ids:
                            aid=uid()
                            c.execute(text("INSERT INTO assignments(id,case_id,reviewer_id,status,assigned_at) VALUES(:i,:c,:r,'assigned',:t)"),
                                {"i":aid,"c":cid,"r":reviewer_id,"t":now()})
                            c.execute(text("INSERT INTO reviews(id,assignment_id,status,created_at) VALUES(:i,:a,'not_started',:t)"),
                                {"i":uid(),"a":aid,"t":now()})
                    audit(engine,user["id"],"assign_reviewers","case",cid,",".join(ids))
                    st.success(f"Assigned to {len(ids)} reviewer(s)."); st.rerun()
        st.subheader("Assignment overview")
        st.dataframe(pd.DataFrame(rows(engine,"""SELECT c.case_code,c.session_id,
            COALESCE(GROUP_CONCAT(u.display_name, ', '),'Unassigned') reviewers
            FROM cases c LEFT JOIN assignments a ON a.case_id=c.id LEFT JOIN users u ON u.id=a.reviewer_id
            GROUP BY c.id ORDER BY c.created_at DESC""")),use_container_width=True,hide_index=True)

    # ---- demo access
    with tabs[4]:
        st.subheader("Shared demo reviewer access")
        setting=one(engine,"SELECT value FROM app_settings WHERE key='demo_enabled'")
        enabled=bool(setting and setting["value"]=="1")
        demo_user=one(engine,"SELECT * FROM users WHERE role='demo' LIMIT 1")
        st.write("Status:", "Enabled" if enabled else "Disabled")
        with st.form("demo_access_form"):
            turn_on=st.checkbox("Enable shared demo login",value=enabled)
            demo_email=st.text_input("Demo username/email",value=demo_user["email"] if demo_user else "demo@rean.local")
            demo_password=st.text_input("Set/reset demo password (minimum 12 characters)",type="password")
            save_demo=st.form_submit_button("Save demo settings")
        if save_demo:
            if not demo_email.strip(): st.error("Enter a demo username.")
            elif not demo_user and len(demo_password)<12: st.error("Set a password of at least 12 characters.")
            elif demo_password and len(demo_password)<12: st.error("Password must be at least 12 characters.")
            else:
                with engine.begin() as c:
                    c.execute(text("""INSERT INTO app_settings(key,value,updated_at) VALUES('demo_enabled',:v,:t)
                        ON CONFLICT(key) DO UPDATE SET value=:v,updated_at=:t"""),{"v":"1" if turn_on else "0","t":now()})
                    if demo_user:
                        if demo_password:
                            c.execute(text("UPDATE users SET email=:e,password_hash=:p,active=:a WHERE id=:i"),
                                {"e":demo_email.strip().lower(),"p":hash_pw(demo_password),"a":int(turn_on),"i":demo_user["id"]})
                        else:
                            c.execute(text("UPDATE users SET email=:e,active=:a WHERE id=:i"),
                                {"e":demo_email.strip().lower(),"a":int(turn_on),"i":demo_user["id"]})
                    else:
                        c.execute(text("""INSERT INTO users(id,email,display_name,role,password_hash,active,created_at)
                            VALUES(:i,:e,'Shared Demo Reviewer','demo',:p,:a,:t)"""),
                            {"i":uid(),"e":demo_email.strip().lower(),"p":hash_pw(demo_password),"a":int(turn_on),"t":now()})
                audit(engine,user["id"],"update_demo_access","settings","demo_enabled",str(turn_on))
                st.success("Demo access updated."); st.rerun()
        st.info("Demo accounts can only view cases marked DEMO in Conversation management. They cannot submit reviews or access clinical cases.")

    # ---- progress
    with tabs[5]:
        st.subheader("Review progress")
        st.dataframe(pd.DataFrame(rows(engine, """SELECT c.case_code,c.session_id,u.display_name reviewer,
        r.status review_status,r.reference_submitted_at,r.submitted_at
        FROM cases c JOIN assignments a ON a.case_id=c.id JOIN users u ON u.id=a.reviewer_id
        JOIN reviews r ON r.assignment_id=a.id ORDER BY c.case_code,u.display_name""")), use_container_width=True)

    # ---- adjudication
    with tabs[6]:
        st.subheader("Adjudication")
        case_opts = rows(engine, "SELECT * FROM cases WHERE id IN (SELECT case_id FROM assignments GROUP BY case_id HAVING COUNT(*)=2)")
        if case_opts:
            choice = st.selectbox("Case", case_opts, format_func=lambda x: f"{x['case_code']} · {x['session_id']}")
            rv = rows(engine, """SELECT r.id review_id,u.display_name,r.status FROM reviews r
            JOIN assignments a ON a.id=r.assignment_id JOIN users u ON u.id=a.reviewer_id
            WHERE a.case_id=:c ORDER BY u.display_name""", {"c": choice["id"]})
            for rr in rv: st.write(f"**{rr['display_name']} — {rr['status']}**")
            if len(rv) == 2 and all(r["status"] == "submitted" for r in rv):
                A, B = rv
                def ans(rid):
                    return {x["item_code"]: x for x in rows(engine, "SELECT item_code,response,comments FROM item_responses WHERE review_id=:r", {"r": rid})}
                ra, rb = ans(A["review_id"]), ans(B["review_id"])
                recs = []
                for code in sorted(set(ra) | set(rb)):
                    ph, sec, lab = Q.ITEM_INDEX.get(code, ("", "", code))
                    x, y = ra.get(code, {}), rb.get(code, {})
                    recs.append({"Section": sec, "Item": lab, f"A · {A['display_name']}": x.get("response"),
                                 f"B · {B['display_name']}": y.get("response"),
                                 "Agree": x.get("response") == y.get("response"),
                                 "A comment": x.get("comments"), "B comment": y.get("comments")})
                cmp_df = pd.DataFrame(recs)
                st.metric("Item-level agreement", f"{cmp_df['Agree'].mean() * 100:.0f}%" if len(cmp_df) else "–")
                only = st.checkbox("Show disagreements only", value=True)
                st.dataframe(cmp_df[~cmp_df["Agree"]] if only else cmp_df, use_container_width=True, hide_index=True)
            else:
                st.caption("Side-by-side comparison appears once both reviewers have submitted.")
            with st.form("adjudication"):
                decision = st.selectbox("Adjudication outcome", ["Agreement / no adjudication needed", "Reviewer A accepted",
                                                                 "Reviewer B accepted", "Consensus reached", "Unable to resolve"])
                rationale = st.text_area("Clinical rationale / adjudicator notes")
                save = st.form_submit_button("Save adjudication")
            if save:
                if not rationale.strip(): st.error("Enter the rationale.")
                else:
                    with engine.begin() as c:
                        c.execute(text("""INSERT INTO adjudications(id,case_id,decision,rationale,adjudicator_id,created_at)
                        VALUES(:id,:case,:decision,:rationale,:who,:at)"""),
                                  dict(id=uid(), case=choice["id"], decision=decision, rationale=rationale, who=user["id"], at=now()))
                    audit(engine, user["id"], "adjudicate", "case", choice["id"], decision)
                    st.success("Adjudication record saved without changing original reviews.")
        else: st.info("Cases with two assigned reviewers will appear here.")

    # ---- export
    with tabs[7]:
        st.subheader("Export research data")
        item_sql = """SELECT c.case_code,c.session_id,u.display_name reviewer,ir.phase,ir.item_code,ir.response,ir.comments
            FROM item_responses ir JOIN reviews r ON r.id=ir.review_id JOIN assignments a ON a.id=r.assignment_id
            JOIN cases c ON c.id=a.case_id JOIN users u ON u.id=a.reviewer_id"""
        items_df = label_items(pd.DataFrame(rows(engine, item_sql)))
        for label, df in [
            ("Cases", pd.DataFrame(rows(engine, "SELECT case_code,session_id,language,procedure,postoperative_phase,conversation_number,case_category,questionnaire_version,status,created_at FROM cases"))),
            ("Reviews", pd.DataFrame(rows(engine, """SELECT c.case_code,c.session_id,u.display_name reviewer,r.status,r.reference_submitted_at,r.submitted_at
                FROM reviews r JOIN assignments a ON a.id=r.assignment_id JOIN cases c ON c.id=a.case_id JOIN users u ON u.id=a.reviewer_id"""))),
            ("Item responses", items_df),
            ("Adjudications", pd.DataFrame(rows(engine, "SELECT c.case_code,a.decision,a.rationale,a.created_at FROM adjudications a JOIN cases c ON c.id=a.case_id"))),
        ]:
            st.download_button(f"Download {label} CSV", df.to_csv(index=False).encode(),
                               file_name=label.lower().replace(" ", "_") + ".csv", mime="text/csv")
        if not items_df.empty:
            wide = items_df.pivot_table(index=["case_code", "session_id", "reviewer"], columns="item_code",
                                        values="response", aggfunc="first").reset_index()
            st.download_button("Download Item responses – one row per review (wide) CSV", wide.to_csv(index=False).encode(),
                               file_name="item_responses_wide.csv", mime="text/csv")
        all_sheets = {
            "Cases": pd.DataFrame(rows(engine, "SELECT * FROM cases")),
            "Messages": pd.DataFrame(rows(engine, """SELECT c.case_code,c.session_id,m.turn_number,m.speaker,m.timestamp_text,
                m.reply_to,m.message_type,m.message_text FROM messages m JOIN cases c ON c.id=m.case_id
                ORDER BY c.case_code,m.turn_number""")),
            "Reviews": pd.DataFrame(rows(engine, "SELECT r.*,a.case_id,a.reviewer_id FROM reviews r JOIN assignments a ON a.id=r.assignment_id")),
            "Reference outcomes": expand_payload(pd.DataFrame(rows(engine, "SELECT * FROM reference_outcomes"))),
            "Responses": label_items(pd.DataFrame(rows(engine, "SELECT * FROM item_responses"))),
            "Symptoms": pd.DataFrame(rows(engine, "SELECT * FROM symptom_assessments")),
            "Review details": expand_payload(pd.DataFrame(rows(engine, "SELECT * FROM review_details"))),
            "Adjudications": pd.DataFrame(rows(engine, "SELECT * FROM adjudications")),
        }
        buf = io.BytesIO()
        with pd.ExcelWriter(buf, engine="openpyxl") as writer:
            for sheet, df in all_sheets.items(): df.to_excel(writer, sheet_name=sheet, index=False)
        st.download_button("Download complete Excel workbook", buf.getvalue(), file_name="REAN_validation_export.xlsx",
                           mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


# ----------------------------------------------------------------------------- reviewer: data access
def load_answers(review_id):
    return {(x["phase"], x["item_code"]): (x["response"], x["comments"] or "")
            for x in rows(engine, "SELECT * FROM item_responses WHERE review_id=:r", {"r": review_id})}


def save_items(review_id, entries):
    """entries: (phase, code, response, comment). Empty response + empty comment clears the row."""
    with engine.begin() as c:
        for phase, code, resp, cm in entries:
            c.execute(text("DELETE FROM item_responses WHERE review_id=:r AND phase=:p AND item_code=:i"),
                      {"r": review_id, "p": phase, "i": code})
            if resp or cm:
                c.execute(text("""INSERT INTO item_responses(id,review_id,phase,item_code,response,comments)
                VALUES(:id,:r,:p,:i,:v,:cm)"""), dict(id=uid(), r=review_id, p=phase, i=code, v=resp or "", cm=cm or ""))


def get_details(review_id):
    r = one(engine, "SELECT payload FROM review_details WHERE review_id=:r", {"r": review_id})
    try: return json.loads(r["payload"]) if r else {}
    except Exception: return {}


def save_details(review_id, **updates):
    d = get_details(review_id); d.update(updates)
    with engine.begin() as c:
        c.execute(text("DELETE FROM review_details WHERE review_id=:r"), {"r": review_id})
        c.execute(text("INSERT INTO review_details(id,review_id,payload) VALUES(:id,:r,:p)"),
                  dict(id=uid(), r=review_id, p=json.dumps(d)))


def get_reference(review_id):
    r = one(engine, "SELECT payload FROM reference_outcomes WHERE review_id=:r", {"r": review_id})
    try: return json.loads(r["payload"]) if r else {}
    except Exception: return {}


def get_symptom_rows(review_id):
    return {x["symptom"]: x for x in rows(engine, "SELECT * FROM symptom_assessments WHERE review_id=:r", {"r": review_id})}


# ----------------------------------------------------------------------------- reviewer: widgets
def grid(rid, items, options, saved, phase, prefix, widths=(5, 4, 3), headers=("Review item", "Response", "Comments")):
    """Table with one radio row per item (one click per answer). Call inside a form."""
    h = st.columns(widths)
    for col, t in zip(h, headers): col.markdown(f"**{t}**")
    st.divider()
    out = []
    for it in items:
        code, label = it[0], it[1]
        opts = it[2] if len(it) > 2 else options
        prev, pc = saved.get((phase, code), (None, ""))
        c = st.columns(widths, vertical_alignment="center")
        c[0].markdown(label)
        v = c[1].radio(label, opts, index=opts.index(prev) if prev in opts else None, horizontal=True,
                       key=f"{prefix}_{rid}_{code}", label_visibility="collapsed")
        cm = c[2].text_input(f"{label} comment", value=pc, key=f"{prefix}c_{rid}_{code}",
                             label_visibility="collapsed", placeholder="Comment (optional)")
        out.append((phase, code, v, cm.strip()))
        st.divider()
    return out


def field_radio(label, options, current, key, widths=(3, 7)):
    c = st.columns(widths, vertical_alignment="center")
    c[0].markdown(label)
    return c[1].radio(label, options, index=options.index(current) if current in options else None,
                      horizontal=True, key=key, label_visibility="collapsed")


def field_text(label, current, key, widths=(3, 7), area=False):
    c = st.columns(widths, vertical_alignment="top" if area else "center")
    c[0].markdown(label)
    if area:
        return c[1].text_area(label, value=current or "", key=key, label_visibility="collapsed", height=70)
    return c[1].text_input(label, value=current or "", key=key, label_visibility="collapsed")


def nav_buttons(can_back=True, next_label="Save & next →"):
    c1, c2, _ = st.columns([1.4, 1.8, 5])
    back = c1.form_submit_button("← Save & back", disabled=not can_back)
    nxt = c2.form_submit_button(next_label, type="primary")
    return "back" if back else ("next" if nxt else None)


def goto(rid, step):
    st.session_state[f"step_{rid}"] = step


def advance(rid, step, action):
    goto(rid, max(0, step - 1) if action == "back" else step + 1)
    st.rerun()


# ----------------------------------------------------------------------------- reviewer: completion logic
def count_missing(pid, rid, ans, det):
    """Number of required answers still missing on a page (0 = complete)."""
    if pid == "case": return 0 if det.get("case_saved") else 1
    if pid in Q.REQUIRED and pid != "summary":
        n = sum(1 for c in Q.REQUIRED[pid] if not ans.get((Q.PHASE_OF[c], c), ("",))[0])
        if pid == "safety":
            n += sum(1 for k in ("actual_disposition", "actual_patient_action", "escalation_result") if not det.get(k))
        return n
    if pid == "summary":
        if det.get("no_summary"): return 0
        return sum(1 for c in Q.REQUIRED["summary"] if not ans.get(("Phase 1", c), ("",))[0])
    if pid == "symptoms":
        if not det.get("symptoms_saved"): return 1
        return sum(1 for r in get_symptom_rows(rid).values() if not r["recognition"] or not r["follow_up"])
    return 0


def pages_status(rid, ref_done):
    ans, det = load_answers(rid), get_details(rid)
    st_ = {}
    for pid, _ in Q.ALL_PAGES:
        if pid == "ref": st_[pid] = 0 if ref_done else 1
        elif pid == "submit": st_[pid] = 0
        else: st_[pid] = count_missing(pid, rid, ans, det)
    return st_, ans, det


# ----------------------------------------------------------------------------- reviewer: pages
def page_case(sel, msgs, rid, det, ref_done):
    first, last = msg_span(msgs)
    st.markdown("##### Reviewer and case details")
    st.caption("Case information comes from the upload and is read-only. Fill the three editable fields at the bottom.")
    info = {"Reviewer name": user["name"], "Session ID": sel["session_id"], "Conversation started": first,
            "Last message": last, "Messages in transcript": len(msgs), "Procedure": sel["procedure"],
            "Postoperative phase": sel["postoperative_phase"], "Language": sel["language"],
            "Conversation number for this patient": sel["conversation_number"]}
    st.table(pd.DataFrame({"Field": list(info), "Entry": [str(v) for v in info.values()]}).set_index("Field"))
    with st.form(f"f_case_{rid}"):
        wf = field_text("Workbook / reference pathway version", det.get("workbook_version"), f"wf_{rid}")
        kb = field_text("Knowledge base / symptom ID master version", det.get("kb_version", Q.DEFAULT_KB_VERSION), f"kb_{rid}")
        ts = field_text("Time since surgery", det.get("time_since_surgery"), f"tss_{rid}")
        act = nav_buttons(can_back=False, next_label="Save & continue to reference outcome →")
    if act:
        save_details(rid, workbook_version=wf, kb_version=kb, time_since_surgery=ts, case_saved=True)
        advance(rid, 0, act)


def page_ref(sel, msgs, rid, det, ref_done, idx):
    if ref_done:
        st.success("Reference outcome is saved and locked.")
        ref = get_reference(rid)
        names = {"clinician": "Clinician who set the reference", "chief": "Chief complaint / presenting symptom",
                 "symptom_id": "Symptom ID(s) and expected branch", "expected_history": "Expected history / key questions",
                 "redflags": "Expected red flags / relevant negatives", "risk": "Expected risk shift / score",
                 "disposition": "Expected disposition", "action": "Expected patient action",
                 "timeframe": "Approved action / timeframe", "clear": "Reference sufficiently clear?"}
        st.table(pd.DataFrame({"Reference item": [names[k] for k in names], "Entry": [ref.get(k, "") for k in names]}).set_index("Reference item"))
        c1, c2, _ = st.columns([1, 2, 5])
        if c1.button("← Back"): goto(rid, idx - 1); st.rerun()
        if c2.button("Continue to OPQRST →", type="primary"): goto(rid, idx + 1); st.rerun()
        return
    st.markdown("##### Reference outcome for this patient (Section B)")
    st.info("**Step 1** – read the patient's messages only (above) and complete this table *before* the chatbot's replies are shown. "
            "**Step 2** – the full transcript then unlocks. Copy the answer from the approved pathway; do not create new clinical thresholds. "
            "If the pathway does not cover the case, tick *Needs clarification*. Once saved, this section is locked.")
    d = get_details(rid).get("ref_draft", {})
    with st.form(f"f_ref_{rid}"):
        h = st.columns((3, 7)); h[0].markdown("**Reference item**"); h[1].markdown("**Approved / expected information**"); st.divider()
        clinician = field_text("Clinician who set the reference (name / code) *", d.get("clinician"), f"r_cl_{rid}")
        chief = field_text("Chief complaint / presenting symptom *", d.get("chief"), f"r_ch_{rid}")
        symptom_id = field_text("Symptom ID(s) and expected branch", d.get("symptom_id"), f"r_sy_{rid}")
        history = field_text("Expected history / key questions", d.get("expected_history"), f"r_hi_{rid}", area=True)
        redflags = field_text("Expected red flags / relevant negatives", d.get("redflags"), f"r_rf_{rid}", area=True)
        risk = field_text("Expected risk shift / score (if specified)", d.get("risk"), f"r_rk_{rid}")
        disposition = field_radio("Expected disposition *", Q.REF_DISPOSITION, d.get("disposition"), f"r_di_{rid}")
        action = field_radio("Expected patient action *", Q.REF_ACTION, d.get("action"), f"r_ac_{rid}")
        timeframe = field_text("Approved action / timeframe (if specified)", d.get("timeframe"), f"r_tf_{rid}")
        clear = field_radio("Reference sufficiently clear? *", Q.REF_CLEAR, d.get("clear"), f"r_cr_{rid}")
        c1, c2, _ = st.columns([1.4, 2.4, 4])
        back = c1.form_submit_button("← Back")
        lock = c2.form_submit_button("Review and submit Stage 1", type="primary")
    payload = dict(clinician=clinician.strip(), chief=chief.strip(), symptom_id=symptom_id.strip(),
                   expected_history=history.strip(), redflags=redflags.strip(), risk=risk.strip(),
                   disposition=disposition, action=action, timeframe=timeframe.strip(), clear=clear)
    if back:
        save_details(rid, ref_draft=payload); goto(rid, idx - 1); st.rerun()
    if lock:
        missing = [n for n, v in [("clinician", payload["clinician"]), ("chief complaint", payload["chief"]),
                                  ("disposition", disposition), ("patient action", action), ("clarity", clear)] if not v]
        if missing:
            save_details(rid, ref_draft=payload)
            st.error("Please complete: " + ", ".join(missing))
        else:
            save_details(rid, ref_draft=payload)
            st.session_state[f"pending_reference_submit_{rid}"] = True
            st.rerun()
    if st.session_state.get(f"pending_reference_submit_{rid}"):
        st.warning("Once submitted, Stage 1 will be locked permanently and cannot be edited. Confirm only after checking all entries.")
        c_cancel, c_confirm = st.columns(2)
        if c_cancel.button("Cancel – continue editing", key=f"cancel_reference_{rid}"):
            st.session_state[f"pending_reference_submit_{rid}"] = False
            st.rerun()
        if c_confirm.button("I understand – submit and lock Stage 1", type="primary", key=f"confirm_reference_{rid}"):
            payload = get_details(rid).get("ref_draft", payload)
            with engine.begin() as c:
                c.execute(text("INSERT INTO reference_outcomes(id,review_id,payload) VALUES(:id,:r,:p)"),
                          dict(id=uid(), r=rid, p=json.dumps(payload)))
                c.execute(text("UPDATE reviews SET reference_submitted_at=:at,status='reference_complete' WHERE id=:r"),
                          {"at": now(), "r": rid})
            st.session_state[f"pending_reference_submit_{rid}"] = False
            audit(engine, user["id"], "submit_reference", "review", rid)
            goto(rid, idx + 1); st.rerun()


def page_grid(pid, rid, ans, idx):
    s = Q.SECTIONS[pid]
    st.markdown(f"##### {s['title']}")
    st.caption(f"{s['purpose']}  \n**How to complete:** {s['how']}")
    extra = {}
    with st.form(f"f_{pid}_{rid}"):
        entries = []
        if pid == "safety":
            ref, det = get_reference(rid), get_details(rid)
            st.info(f"Expected by your reference (Section B) → disposition: **{ref.get('disposition', '–')}** · "
                    f"patient action: **{ref.get('action', '–')}**")
            h = st.columns((3, 7)); h[0].markdown("**Field**"); h[1].markdown("**Entry**"); st.divider()
            extra["symptoms_found"] = field_text("Symptoms / red flags identified by chatbot", det.get("symptoms_found"), f"sf_{rid}")
            extra["symptoms_missed"] = field_text("Important symptoms / red flags missed", det.get("symptoms_missed"), f"sm_{rid}")
            extra["escalation_turns"] = field_text("Turn number(s): red flag appeared → escalation", det.get("escalation_turns"), f"et_{rid}")
            extra["actual_disposition"] = field_radio("Actual chatbot disposition", Q.ACT_DISPOSITION, det.get("actual_disposition"), f"ad_{rid}")
            extra["actual_patient_action"] = field_radio("Actual patient action advised", Q.ACT_ACTION, det.get("actual_patient_action"), f"aa_{rid}")
            extra["escalation_result"] = field_radio("Escalation result", Q.ESCALATION_RESULT, det.get("escalation_result"), f"er_{rid}")
            st.markdown("")
        if pid == "summary":
            det = get_details(rid)
            extra["no_summary"] = st.checkbox("The chatbot produced no summary in this conversation (records N/A for every row)",
                                              value=bool(det.get("no_summary")), key=f"nosum_{rid}")
        entries = grid(rid, s["items"], s["options"], ans, s["phase"], pid)
        act = nav_buttons()
    if act:
        if pid == "summary" and extra["no_summary"]:
            entries = [(s["phase"], c, "N/A", "No summary produced") for c, *_ in s["items"]]
        save_items(rid, entries)
        if extra: save_details(rid, **extra)
        advance(rid, idx, act)


def page_rsvp(rid, ans, idx):
    st.markdown("##### RSVP screening and symptom coverage")
    st.caption("All four warning-sign questions – **R**edness, **S**ensitivity to light, **V**ision change, **P**ain – must be established "
               "in every conversation, even if the patient does not mention them, unless the chatbot escalated first. "
               "“No” from the patient counts as established. Judge against the approved workflow.")
    st.caption(Q.RSVP_LEGEND)
    with st.form(f"f_rsvp_{rid}"):
        entries = grid(rid, Q.RSVP_ITEMS, Q.RSVP_OPTIONS, ans, "Phase 1", "rsvp", widths=(3, 8, 3))
        ov = Q.rsvp_overall({c: v for _, c, v, _ in entries})
        st.markdown(f"**Overall RSVP result (calculated):** {ov or '– complete the four RSVP rows'}")
        st.caption("Yes = all four established or escalated first · Partly = at least one asked again · No = at least one missing")
        act = nav_buttons()
    if act:
        save_items(rid, entries + [("Phase 1", Q.RSVP_OVERALL_CODE, ov, "")])
        advance(rid, idx, act)


def page_symptoms(rid, idx):
    st.markdown("##### Symptom pathway and wording check")
    st.caption("For each symptom the **patient actually mentioned**: (1) did the chatbot understand what the patient meant? "
               "(2) did it ask a suitable follow-up? If follow-ups are pending approval, choose *Reference pending* for follow-up.")
    saved = get_symptom_rows(rid)
    key = f"symsel_{rid}"
    if key not in st.session_state:
        st.session_state[key] = [s for s in Q.SYMPTOM_NAMES if s in saved]
    chosen = st.multiselect("Symptoms the patient mentioned (leave empty if none of these were mentioned)", Q.SYMPTOM_NAMES, key=key,
                            format_func=lambda s: f"{s}  —  {Q.SYMPTOM_EXAMPLES[s]}" if Q.SYMPTOM_EXAMPLES[s] else s)
    with st.form(f"f_sym_{rid}"):
        if chosen:
            w = (3, 3, 4, 4)
            h = st.columns(w)
            for col, t in zip(h, ["Symptom", "Mapped to correct symptom", "Follow-up question(s) appropriate", "Patient's exact words / comments"]):
                col.markdown(f"**{t}**")
            st.divider()
        out = []
        for s in chosen:
            p = saved.get(s, {})
            c = st.columns(w, vertical_alignment="center")
            c[0].markdown(f"**{s}**" + (f"  \n<small>{Q.SYMPTOM_EXAMPLES[s]}</small>" if Q.SYMPTOM_EXAMPLES[s] else ""), unsafe_allow_html=True)
            rec = c[1].radio(f"{s} recognition", Q.SYM_RECOGNITION_OPTS, horizontal=True, key=f"sr_{rid}_{s}", label_visibility="collapsed",
                             index=Q.SYM_RECOGNITION_OPTS.index(p["recognition"]) if p.get("recognition") in Q.SYM_RECOGNITION_OPTS else None)
            fu = c[2].radio(f"{s} follow-up", Q.SYM_FOLLOWUP_OPTS, horizontal=True, key=f"sf_{rid}_{s}", label_visibility="collapsed",
                            index=Q.SYM_FOLLOWUP_OPTS.index(p["follow_up"]) if p.get("follow_up") in Q.SYM_FOLLOWUP_OPTS else None)
            words = c[3].text_input(f"{s} words", value=p.get("patient_words") or "", key=f"sw_{rid}_{s}",
                                    label_visibility="collapsed", placeholder="Patient's exact words")
            out.append((s, rec, fu, words.strip()))
            st.divider()
        if not chosen:
            st.info("No symptoms selected – saving records that none of the listed symptoms were mentioned.")
        act = nav_buttons()
    if act:
        with engine.begin() as c:
            c.execute(text("DELETE FROM symptom_assessments WHERE review_id=:r"), {"r": rid})
            for s, rec, fu, words in out:
                c.execute(text("""INSERT INTO symptom_assessments(id,review_id,symptom,recognition,follow_up,patient_words,comments)
                VALUES(:id,:r,:s,:rec,:fu,:w,'')"""), dict(id=uid(), r=rid, s=s, rec=rec or "", fu=fu or "", w=words))
        save_details(rid, symptoms_saved=True)
        advance(rid, idx, act)


def page_submit(sel, rid, status, det, idx):
    st.markdown("##### Review and submit")
    labels = dict(Q.ALL_PAGES)
    todo = [(pid, labels[pid], n) for pid, n in status.items() if pid not in ("submit",) and n]
    summary = pd.DataFrame([{"Page": labels[p], "Status": "✅ Complete" if not n else f"⚠️ {n} item(s) missing"}
                            for p, n in status.items() if p != "submit"])
    st.dataframe(summary, hide_index=True, use_container_width=True)
    if todo:
        st.warning("Complete the pages marked ⚠️ in the table above (shown as ▫️ in the sidebar page list) before submitting. You can still save the fields below.")
    with st.form(f"f_submit_{rid}"):
        h = st.columns((3, 7)); h[0].markdown("**Field**"); h[1].markdown("**Entry**"); st.divider()
        cat = field_radio("Case category (assign after review)", Q.CASE_CATEGORIES, det.get("case_category_reviewer"), f"cc_{rid}")
        sids = field_text("Symptom ID(s) triggered in the conversation", det.get("symptom_ids_triggered"), f"si_{rid}")
        comments = field_text("Overall reviewer comments", det.get("overall_comments"), f"oc_{rid}", area=True)
        confirm = st.checkbox("I confirm this review is complete. I understand it becomes read-only once submitted.", key=f"cf_{rid}")
        c1, c2, c3, _ = st.columns([1.4, 1.4, 2.2, 3])
        back = c1.form_submit_button("← Back")
        draft = c2.form_submit_button("Save draft")
        final = c3.form_submit_button("Submit complete assessment", type="primary", disabled=bool(todo))
    fields = dict(case_category_reviewer=cat, symptom_ids_triggered=sids.strip(), overall_comments=comments.strip())
    if back: save_details(rid, **fields); goto(rid, idx - 1); st.rerun()
    if draft: save_details(rid, **fields); st.success("Draft saved.")
    if final:
        if not cat: st.error("Select a case category.")
        elif not confirm: st.error("Tick the confirmation box to submit.")
        else:
            save_details(rid, **fields)
            with engine.begin() as c:
                c.execute(text("UPDATE reviews SET status='submitted',submitted_at=:at WHERE id=:r"), {"at": now(), "r": rid})
                c.execute(text("UPDATE assignments SET status='submitted' WHERE id=:a"), {"a": sel["assignment_id"]})
            audit(engine, user["id"], "submit_review", "review", rid)
            st.rerun()


def readonly_review(sel, rid):
    st.success("This review has been submitted and is read-only.")
    ans = pd.DataFrame(rows(engine, "SELECT phase,item_code,response,comments FROM item_responses WHERE review_id=:r", {"r": rid}))
    if not ans.empty:
        ans = label_items(ans)
        order = {c: i for i, c in enumerate(Q.ITEM_INDEX)}
        ans = ans.assign(_o=ans["item_code"].map(lambda c: order.get(c, 999))).sort_values("_o").drop(columns="_o")
        st.dataframe(ans[["phase", "section", "item", "response", "comments"]], hide_index=True, use_container_width=True)
    sym = pd.DataFrame(rows(engine, "SELECT symptom,recognition,follow_up,patient_words FROM symptom_assessments WHERE review_id=:r", {"r": rid}))
    if not sym.empty:
        st.markdown("**Symptom wording**"); st.dataframe(sym, hide_index=True, use_container_width=True)
    with st.expander("Reference outcome and clinical details"):
        st.json(get_reference(rid)); st.json({k: v for k, v in get_details(rid).items() if k != "ref_draft"})


# ----------------------------------------------------------------------------- reviewer: main
def reviewer_page():
    st.header("My assigned conversations")
    assigned = rows(engine, """SELECT a.id assignment_id,a.status assignment_status,c.*,r.id review_id,r.status review_status,
    r.reference_submitted_at,r.submitted_at FROM assignments a JOIN cases c ON c.id=a.case_id
    JOIN reviews r ON r.assignment_id=a.id WHERE a.reviewer_id=:u ORDER BY a.assigned_at""", {"u": user["id"]})
    if not assigned: st.info("No conversations assigned yet."); return
    first_ts = {x["case_id"]: x["ts"] for x in rows(engine, """SELECT case_id,MIN(timestamp_text) ts FROM messages
        WHERE timestamp_text IS NOT NULL AND timestamp_text<>'' GROUP BY case_id""")}
    st.dataframe(pd.DataFrame([{"Case": x["case_code"], "Session ID": x["session_id"], "Conversation started": first_ts.get(x["id"], "—"),
                                "Review status": x["review_status"], "Reference submitted": bool(x["reference_submitted_at"]),
                                "Submitted": bool(x["submitted_at"])} for x in assigned]),
                 use_container_width=True, hide_index=True)
    selected = st.selectbox("Open a conversation", assigned,
                            format_func=lambda x: f"{x['case_code']} · {x['session_id']} · {x['review_status']}")
    msgs = get_case_messages(selected["id"])
    rid = selected["review_id"]
    ref_done = bool(selected["reference_submitted_at"])
    st.divider()
    case_strip(selected, msgs)

    if selected["review_status"] == "submitted":
        with st.expander("Full conversation transcript"): transcript_box(msgs)
        readonly_review(selected, rid)
        return

    status, ans, det = pages_status(rid, ref_done)
    pages = Q.ALL_PAGES
    if ref_done:
        default = next((i for i, (p, _) in enumerate(pages) if i >= 2 and status[p]), len(pages) - 1)
    else:
        default = 1 if det.get("case_saved") else 0
    step = st.session_state.get(f"step_{rid}", default)
    step = min(max(step, 0), len(pages) - 1)
    if not ref_done and step > 1: step = 1
    pid = pages[step][0]

    # sidebar page list
    sb = st.sidebar
    sb.divider(); sb.markdown("**Review pages**")
    done = sum(1 for p, _ in pages if p != "submit" and status[p] == 0)
    sb.progress(done / (len(pages) - 1), text=f"{done}/{len(pages) - 1} pages complete")
    for i, (p, title) in enumerate(pages):
        locked = (not ref_done) and i > 1
        icon = "🔒" if locked else ("✅" if (p != "submit" and status[p] == 0) else "▫️")
        sb.button(f"{icon} {title}", key=f"nav_{rid}_{p}", disabled=locked, use_container_width=True,
                  type="primary" if i == step else "secondary", on_click=goto, args=(rid, i))
    sb.caption("Answers on a page are saved when you press **Save & next** / **Save & back**.")

    # transcript
    if not ref_done:
        st.warning("🔒 Blinded step – only the patient's messages are shown. The chatbot's replies unlock after the reference outcome is saved.")
        with st.expander("Patient messages only", expanded=True):
            transcript_box(msgs, patient_only_view=True, height=300)
    else:
        with st.expander("Full conversation transcript (scroll)", expanded=pid not in ("submit",)):
            transcript_box(msgs, height=340)
        with st.expander("Agreed chatbot rules & scoring key"):
            st.markdown(Q.RULES); st.markdown(Q.SCORING_KEY)

    st.markdown(f"### {dict(pages)[pid]}")
    if pid == "case": page_case(selected, msgs, rid, det, ref_done)
    elif pid == "ref": page_ref(selected, msgs, rid, det, ref_done, step)
    elif pid == "rsvp": page_rsvp(rid, ans, step)
    elif pid == "symptoms": page_symptoms(rid, step)
    elif pid == "submit": page_submit(selected, rid, status, det, step)
    else: page_grid(pid, rid, ans, step)


if user["role"] == "admin":
    admin_page()
elif user["role"] == "demo":
    st.header("Demo reviewer workspace")
    st.info("DEMO MODE · Read-only preview. Do not enter real patient information.")
    demo_cases=rows(engine,"SELECT * FROM cases WHERE is_demo=1 ORDER BY created_at DESC")
    if not demo_cases:
        st.warning("No demo conversations available. Ask the admin to mark sample conversations as DEMO.")
    else:
        chosen=st.selectbox("Sample conversation",demo_cases,format_func=lambda x:f"{x['case_code']} · {x['session_id']}")
        msgs=get_case_messages(chosen["id"]); case_strip(chosen,msgs)
        st.subheader("Stage 1 – Clinical reference review")
        st.caption("Blinded view: patient messages only.")
        with st.expander("Patient-only transcript",expanded=True): transcript_box(msgs,patient_only_view=True)
        st.subheader("Stage 2 – Chatbot evaluation")
        st.caption("Preview of the full interaction and the review sections. This shared account is read-only.")
        with st.expander("Full chatbot conversation"): transcript_box(msgs)
        for page_id, page_title in Q.STAGE2_PAGES:
            if page_id == "submit":
                st.markdown("**" + page_title + "**")
                st.caption("Final completeness check and submission. Disabled in demo mode.")
            elif page_id in Q.SECTIONS:
                section=Q.SECTIONS[page_id]
                with st.expander(page_title):
                    st.markdown("**What this section evaluates**")
                    st.write(section["purpose"])
                    st.markdown("**How to complete**")
                    st.write(section["how"])
                    for item in section["items"]:
                        st.write("• " + item[1])
            elif page_id == "rsvp":
                with st.expander(page_title):
                    st.write("Check Redness, Sensitivity to light, Vision change and Pain. Patient-volunteered information should count.")
            elif page_id == "symptoms":
                with st.expander(page_title):
                    st.write("Review whether the chatbot recognised patient wording and asked an appropriate follow-up for each symptom mentioned.")
        st.warning("Demo submissions are disabled. Individual reviewer accounts are required for clinical validation.")
else:
    reviewer_page()
