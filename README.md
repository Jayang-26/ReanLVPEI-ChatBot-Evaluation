# ReanLVPEI ChatBot Evaluation

Streamlit portal for two-stage evaluation of the REAN LVPEI chatbot.
**De-identified data only.**

## Run locally
```bash
python -m venv .venv && source .venv/bin/activate    # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env        # then set ADMIN_EMAIL and ADMIN_PASSWORD
streamlit run app.py
```
On Streamlit Community Cloud, put `ADMIN_EMAIL` / `ADMIN_PASSWORD` (and optionally `DATABASE_URL`) in app **Secrets**.
SQLite (`database/rean.db`) is used by default but is wiped on Cloud redeploys – use `DATABASE_URL` (e.g. a hosted PostgreSQL) for real data.
Restart the app after changing the admin password.

## Workflow
1. **Admin** uploads transcripts (TXT / DOCX / CSV / XLSX), checks the previewed Session ID and timestamps, creates reviewer accounts, assigns each case to two reviewers, tracks progress, adjudicates disagreements and exports data.
2. **Reviewer** sees only assigned cases. Stage 1 is blinded (patient messages only) and requires explicit confirmation before it is permanently locked. Stage 2 remains editable and revisitable until final submission. The shared demo account can only view cases marked DEMO and cannot submit clinical reviews.

## Transcript formats
- TXT / DOCX: `[2025-01-31 10:32:05] PATIENT: …` / `BOT: …`, optional `Session ID: …` header line, optional `BOT (reply to 3): …`.
- CSV: columns `session_id, speaker, message, timestamp, turn, reply_to, type` (names are matched loosely). Several sessions in one CSV become separate conversations. XLSX/XLSM: each worksheet containing a supported transcript table is parsed; multiple sessions are split by session ID.
- Examples in `sample_data/`.

## Layout
| Path | Purpose |
|---|---|
| `app.py` | Streamlit app (login, admin, demo access, reviewer wizard) |
| `modules/questionnaire.py` | All questionnaire pages, items, labels and options – edit here to change the form |
| `modules/parser.py` | Transcript parser |
| `modules/db.py`, `database/schema.sql` | Database helpers and schema |
| `pages/` | Reserved for extra Streamlit pages (files placed here appear in the sidebar) |
| `tests/` | `pytest` suite |

## Tests
```bash
pytest
```
