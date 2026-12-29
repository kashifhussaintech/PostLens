"""PostLens Pro (user-provided base, merged into unified app as /pro blueprint).
Free-only: Remotive + Arbeitnow public APIs, SQLite, reportlab.
SMTP live send only via env opt-in; default simulate. Never invents leads/emails.
"""
import csv
import html
import io
import json
import os
import re
import sqlite3
import urllib.parse
import urllib.request
import webbrowser
from datetime import datetime, timezone
from pathlib import Path

from flask import Blueprint, Flask, Response, jsonify, redirect, render_template_string, request, send_file
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import HRFlowable, Paragraph, SimpleDocTemplate, Spacer

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = Path(os.environ.get("POSTLENS_DB", BASE_DIR / "data" / "postlens_pro.db"))
PROFILE_PATH = BASE_DIR / "profile.json"

pro_bp = Blueprint("pro", __name__, url_prefix="/pro")
pro_bp.before_request(lambda: init_db())

EMAIL_RE = re.compile(r"[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}")
URL_RE = re.compile(r"https?://[^\s\"'<>)]+")
BAD_EMAIL_HINTS = ("example.com", "sentry.io", "wixpress.com", ".png", ".jpg", ".svg")


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def db():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with db() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS leads (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                source TEXT NOT NULL,
                source_url TEXT NOT NULL,
                source_key TEXT UNIQUE NOT NULL,
                company TEXT NOT NULL,
                website TEXT DEFAULT '',
                title TEXT NOT NULL,
                location TEXT DEFAULT '',
                remote INTEGER DEFAULT 0,
                recruiter_name TEXT DEFAULT '',
                recruiter_email TEXT DEFAULT '',
                email_key TEXT DEFAULT '',
                description TEXT DEFAULT '',
                matched_skills TEXT DEFAULT '',
                status TEXT DEFAULT 'New',
                is_duplicate_email INTEGER DEFAULT 0,
                email_draft TEXT DEFAULT '',
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS outreach_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                email_key TEXT NOT NULL,
                lead_id INTEGER,
                company TEXT,
                title TEXT,
                action TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute("CREATE TABLE IF NOT EXISTS do_not_contact (email_key TEXT PRIMARY KEY, added_at TEXT)")
        cols = [r[1] for r in conn.execute("PRAGMA table_info(outreach_log)")]
        for col in ("kind", "mode"):
            if col not in cols:
                conn.execute(f"ALTER TABLE outreach_log ADD COLUMN {col} TEXT DEFAULT ''")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS fetch_meta (
                source TEXT PRIMARY KEY,
                last_fetch TEXT NOT NULL,
                count INTEGER DEFAULT 0
            )
            """
        )


def load_profile():
    if PROFILE_PATH.exists():
        return json.loads(PROFILE_PATH.read_text(encoding="utf-8-sig"))
    return {
        "name": "Your Name",
        "email": "you@example.com",
        "phone": "",
        "location": "",
        "linkedin": "",
        "github": "",
        "education": "",
        "skills": ["Python", "SQL", "Machine Learning"],
        "certifications": [],
        "experience": [],
        "projects": [],
        "achievements": [],
    }


def norm_url(url: str) -> str:
    if not url:
        return ""
    p = urllib.parse.urlparse(url.strip())
    return f"{p.scheme.lower()}://{p.netloc.lower()}{p.path.rstrip('/')}"


def norm_email(email: str) -> str:
    return (email or "").strip().lower()


def strip_html(raw: str) -> str:
    text = re.sub(r"<(script|style).*?>.*?</\1>", " ", raw or "", flags=re.S | re.I)
    text = re.sub(r"<br\s*/?>|</p>|</li>", "\n", text, flags=re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    return re.sub(r"[ \t]+", " ", text).strip()


def extract_email(text: str) -> str:
    for m in EMAIL_RE.findall(text or ""):
        low = m.lower()
        if not any(h in low for h in BAD_EMAIL_HINTS):
            return low
    return ""


def extract_website(raw_html: str, fallback_url: str) -> str:
    for u in URL_RE.findall(raw_html or ""):
        if any(skip in u.lower() for skip in ("remotive.com", "arbeitnow.com", "w3.org", ".png", ".jpg", ".svg")):
            continue
        p = urllib.parse.urlparse(u)
        if p.netloc:
            return f"{p.scheme}://{p.netloc}"
    return fallback_url


def match_skills(text: str, skills: list[str]) -> list[str]:
    low = (text or "").lower()
    return [s for s in skills if re.search(r"\b" + re.escape(s.lower()) + r"\b", low)]


def build_email_draft(profile: dict, lead: dict) -> str:
    first = (lead.get("recruiter_name") or "").split(" ")[0].strip() or "Hiring Team"
    matched = [s.strip() for s in (lead.get("matched_skills") or "").split(",") if s.strip()]
    skill_line = ", ".join(matched[:4]) if matched else ", ".join(profile.get("skills", [])[:3])
    project = (profile.get("projects") or ["built end-to-end Python and AI projects"])[0]
    links = " | ".join(x for x in (profile.get("github"), profile.get("linkedin")) if x)
    return (
        f"Subject: Application for {lead['title']} — {profile['name']}\n\n"
        f"Hi {first},\n\n"
        f"I came across the {lead['title']} opening at {lead['company']} ({lead['location'] or 'Remote'}) "
        f"and would love to be considered.\n\n"
        f"My background aligns closely with {skill_line}. Recently, I worked on {project}\n\n"
        f"I have attached my tailored CV for this role. "
        f"{('Links: ' + links + chr(10) + chr(10)) if links else ''}"
        f"Would you be open to a quick chat about how I can contribute?\n\n"
        f"Best regards,\n"
        f"{profile['name']}\n"
        f"{profile.get('email', '')}"
        f"{(' | ' + profile['phone']) if profile.get('phone') else ''}"
    )


def upsert_lead(data: dict) -> tuple[bool, str]:
    profile = load_profile()
    source_key = norm_url(data.get("source_url", "")) or f"{data.get('company','')}|{data.get('title','')}"
    email_clean = norm_email(data.get("recruiter_email", ""))
    matched = match_skills(f"{data.get('title','')} {data.get('description','')}", profile.get("skills", []))
    is_dup_email = 0

    with db() as conn:
        if email_clean:
            existing_mail = conn.execute(
                "SELECT id FROM leads WHERE email_key = ? AND source_key != ?", (email_clean, source_key)
            ).fetchone()
            logged_mail = conn.execute(
                "SELECT id FROM outreach_log WHERE email_key = ? AND action IN ('Sent','Do Not Contact')",
                (email_clean,),
            ).fetchone()
            if existing_mail or logged_mail:
                is_dup_email = 1

        exists = conn.execute("SELECT id FROM leads WHERE source_key = ?", (source_key,)).fetchone()
        if exists:
            return False, "duplicate_url"

        draft = build_email_draft(
            profile,
            {
                "recruiter_name": data.get("recruiter_name", ""),
                "title": data.get("title", ""),
                "company": data.get("company", ""),
                "location": data.get("location", ""),
                "matched_skills": ", ".join(matched),
            },
        )
        conn.execute(
            """
            INSERT INTO leads (
                source, source_url, source_key, company, website, title, location, remote,
                recruiter_name, recruiter_email, email_key, description, matched_skills,
                status, is_duplicate_email, email_draft, created_at
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                data.get("source", "Manual"),
                data.get("source_url", ""),
                source_key,
                data.get("company", "").strip() or "Unknown",
                data.get("website", "").strip(),
                data.get("title", "").strip() or "Untitled Role",
                data.get("location", "").strip(),
                1 if data.get("remote") else 0,
                data.get("recruiter_name", "").strip(),
                email_clean,
                email_clean,
                data.get("description", "")[:4000],
                ", ".join(matched),
                "Duplicate Email" if is_dup_email else "New",
                is_dup_email,
                draft,
                now_iso(),
            ),
        )
    return True, "added"


def fetch_json(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": "PostLensPro/1.0 (Local Internship Tool)"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


@pro_bp.route("/api/fetch", methods=["POST"])
def api_fetch():
    """Live fetch from free no-key APIs, relevance-filtered, deduped in SQLite."""
    body = request.get_json(silent=True) or {}
    keyword = (body.get("keyword") or "python").strip()
    source = (body.get("source") or "all").strip().lower()
    added = skipped = irrelevant = 0
    errors = []
    plan = []
    if source in ("all", "remotive"):
        q = urllib.parse.urlencode({"search": keyword, "limit": 50})
        plan.append(("Remotive", f"https://remotive.com/api/remote-jobs?{q}",
                     lambda d: parse_remotive(d)))
    if source in ("all", "arbeitnow"):
        plan.append(("Arbeitnow", "https://www.arbeitnow.com/api/job-board-api",
                     lambda d: parse_arbeitnow(d, keyword)))
    for name, url, parser in plan:
        try:
            leads = parser(fetch_json(url))
            for lead in leads:
                if relevance_score(lead["title"], lead["description"],
                                   lead["location"], lead["remote"]) < 50:
                    irrelevant += 1
                    continue
                ok, _ = upsert_lead(lead)
                added += 1 if ok else 0
                skipped += 0 if ok else 1
            with db() as conn:
                conn.execute(
                    "INSERT OR REPLACE INTO fetch_meta (source, last_fetch, count) VALUES (?,?,?)",
                    (name, now_iso(), len(leads)))
        except Exception as e:
            errors.append(f"{name}: {e}")
    return jsonify({"added": added, "skipped_duplicates": skipped,
                    "skipped_irrelevant": irrelevant, "errors": errors})


@pro_bp.route("/api/leads", methods=["GET", "POST"])
def api_leads():
    if request.method == "POST":
        d = request.get_json(silent=True) or {}
        ok, msg = upsert_lead(
            {
                "source": "Manual",
                "source_url": d.get("source_url", ""),
                "company": d.get("company", ""),
                "website": d.get("website", ""),
                "title": d.get("title", ""),
                "location": d.get("location", ""),
                "remote": bool(d.get("remote")),
                "recruiter_name": d.get("recruiter_name", ""),
                "recruiter_email": d.get("recruiter_email", ""),
                "description": d.get("description", ""),
            }
        )
        return jsonify({"ok": ok, "result": msg}), (201 if ok else 409)

    q = (request.args.get("q") or "").strip().lower()
    with db() as conn:
        rows = conn.execute("SELECT * FROM leads ORDER BY id DESC").fetchall()
    out = [dict(r) for r in rows]
    if q:
        out = [
            r
            for r in out
            if q in (r["company"] + " " + r["title"] + " " + r["recruiter_email"] + " " + r["status"]).lower()
        ]
    return jsonify(out)


@pro_bp.route("/api/leads/<int:lead_id>", methods=["PATCH", "DELETE"])
def api_lead_item(lead_id: int):
    if request.method == "DELETE":
        with db() as conn:
            conn.execute("DELETE FROM leads WHERE id = ?", (lead_id,))
        return jsonify({"ok": True})

    d = request.get_json(silent=True) or {}
    profile = load_profile()
    with db() as conn:
        row = conn.execute("SELECT * FROM leads WHERE id = ?", (lead_id,)).fetchone()
        if not row:
            return jsonify({"error": "Not found"}), 404
        lead = dict(row)

        recruiter_name = d.get("recruiter_name", lead["recruiter_name"]).strip()
        recruiter_email = norm_email(d.get("recruiter_email", lead["recruiter_email"]))
        website = d.get("website", lead["website"]).strip()
        status = d.get("status", lead["status"]).strip()
        email_draft = d.get("email_draft", lead["email_draft"])

        is_dup = 0
        if recruiter_email:
            dup_lead = conn.execute(
                "SELECT id FROM leads WHERE email_key = ? AND id != ?", (recruiter_email, lead_id)
            ).fetchone()
            dup_log = conn.execute(
                "SELECT id FROM outreach_log WHERE email_key = ? AND action IN ('Sent','Do Not Contact') AND lead_id != ?",
                (recruiter_email, lead_id),
            ).fetchone()
            if dup_lead or dup_log:
                is_dup = 1
                if status == "Sent":
                    return jsonify(
                        {"error": f"Duplicate blocked: {recruiter_email} was already logged or exists on another lead."}
                    ), 409

        if d.get("regenerate_draft"):
            lead_for_draft = {
                **lead,
                "recruiter_name": recruiter_name,
            }
            email_draft = build_email_draft(profile, lead_for_draft)

        conn.execute(
            """
            UPDATE leads
            SET recruiter_name=?, recruiter_email=?, email_key=?, website=?, status=?,
                is_duplicate_email=?, email_draft=?
            WHERE id=?
            """,
            (recruiter_name, recruiter_email, recruiter_email, website, status, is_dup, email_draft, lead_id),
        )
        if status in ("Sent", "Do Not Contact") and recruiter_email:
            conn.execute(
                "INSERT INTO outreach_log (email_key, lead_id, company, title, action, created_at) VALUES (?,?,?,?,?,?)",
                (recruiter_email, lead_id, lead["company"], lead["title"], status, now_iso()),
            )
    return jsonify({"ok": True, "is_duplicate_email": is_dup, "email_draft": email_draft})


@pro_bp.route("/api/cv/<int:lead_id>.pdf")
def api_cv_pdf(lead_id: int):
    profile = load_profile()
    with db() as conn:
        row = conn.execute("SELECT * FROM leads WHERE id = ?", (lead_id,)).fetchone()
    if not row:
        return Response("Lead not found", status=404)
    lead = dict(row)
    jd_low = f"{lead['title']} {lead['description']}".lower()

    skills = profile.get("skills", [])
    ranked_skills = sorted(skills, key=lambda s: (0 if s.lower() in jd_low else 1, skills.index(s)))
    projects = profile.get("projects", [])
    ranked_projects = sorted(
        projects,
        key=lambda p: -sum(1 for w in re.findall(r"[a-zA-Z]{4,}", jd_low) if w in p.lower()),
    )

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=letter, leftMargin=0.6*inch, rightMargin=0.6*inch, topMargin=0.55*inch, bottomMargin=0.55*inch)
    styles = getSampleStyleSheet()
    name_style = ParagraphStyle("Name", parent=styles["Heading1"], fontSize=18, textColor=colors.HexColor("#0f172a"), spaceAfter=2)
    contact_style = ParagraphStyle("Contact", parent=styles["Normal"], fontSize=9.5, textColor=colors.HexColor("#475569"), spaceAfter=6)
    sec_style = ParagraphStyle("Sec", parent=styles["Heading2"], fontSize=11, textColor=colors.HexColor("#0f766e"), spaceBefore=10, spaceAfter=3)
    body_style = ParagraphStyle("Body", parent=styles["Normal"], fontSize=9.5, leading=13, spaceAfter=3)

    story = [Paragraph(html.escape(profile.get("name", "")), name_style)]
    contact = " | ".join(
        x for x in (profile.get("location"), profile.get("email"), profile.get("phone"), profile.get("linkedin"), profile.get("github")) if x
    )
    story.append(Paragraph(html.escape(contact), contact_style))
    story.append(HRFlowable(width="100%", thickness=1, color=colors.HexColor("#cbd5e1")))

    story.append(Paragraph(f"TARGET ROLE: {html.escape(lead['title'])} — {html.escape(lead['company'])}", sec_style))
    if profile.get("education"):
        story.append(Paragraph("EDUCATION", sec_style))
        story.append(Paragraph(html.escape(profile["education"]), body_style))

    story.append(Paragraph("KEY SKILLS (TAILORED TO ROLE)", sec_style))
    story.append(Paragraph(html.escape(" • ".join(ranked_skills)), body_style))

    if profile.get("experience"):
        story.append(Paragraph("EXPERIENCE", sec_style))
        for e in profile["experience"]:
            story.append(Paragraph(f"• {html.escape(e)}", body_style))

    if ranked_projects:
        story.append(Paragraph("RELEVANT PROJECTS", sec_style))
        for p in ranked_projects:
            story.append(Paragraph(f"• {html.escape(p)}", body_style))

    if profile.get("certifications"):
        story.append(Paragraph("CERTIFICATIONS", sec_style))
        for c in profile["certifications"]:
            story.append(Paragraph(f"• {html.escape(c)}", body_style))

    if profile.get("achievements"):
        story.append(Paragraph("ACHIEVEMENTS", sec_style))
        for a in profile["achievements"]:
            story.append(Paragraph(f"• {html.escape(a)}", body_style))

    doc.build(story)
    buf.seek(0)
    safe_co = re.sub(r"[^a-zA-Z0-9]+", "_", lead["company"]).strip("_") or "Company"
    return send_file(buf, mimetype="application/pdf", as_attachment=True, download_name=f"CV_{safe_co}.pdf")


@pro_bp.route("/api/export.csv")
def api_export_csv():
    with db() as conn:
        rows = conn.execute("SELECT * FROM leads ORDER BY id DESC").fetchall()
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["ID", "Source", "Company", "Website", "Title", "Location", "Recruiter Name", "Recruiter Email", "Status", "Duplicate Email", "Matched Skills", "Source URL"])
    for r in rows:
        w.writerow([r["id"], r["source"], r["company"], r["website"], r["title"], r["location"], r["recruiter_name"], r["recruiter_email"], r["status"], "Yes" if r["is_duplicate_email"] else "No", r["matched_skills"], r["source_url"]])
    return Response(out.getvalue(), mimetype="text/csv", headers={"Content-Disposition": "attachment; filename=postlens_leads.csv"})


RELEVANT_TERMS = ("machine learning", "ml engineer", "ai engineer", "artificial intelligence",
                  "generative ai", "genai", "llm", "data science", "data scientist",
                  "data analyst", "software engineer", "software developer", "backend",
                  "python", "full stack", "full-stack", "intern")


def relevance_score(title, description, location, remote):
    hay = f"{title} {description}".lower()
    title_low = (title or "").lower()
    score = sum(10 for k in RELEVANT_TERMS if k in hay)
    score += sum(20 for k in RELEVANT_TERMS if k in title_low)  # title matches weigh most
    if "intern" in hay:
        score += 15
    loc = (location or "").lower()
    if any(x in loc for x in ("india", "hyderabad", "bangalore", "bengaluru")):
        score += 20
    if remote or "remote" in loc or "worldwide" in loc:
        score += 10
    return score


def parse_remotive(payload):
    out = []
    for j in payload.get("jobs", []):
        raw = j.get("description", "")
        out.append({"source": "Remotive", "source_url": j.get("url", ""),
                    "company": j.get("company_name", ""),
                    "website": extract_website(raw, j.get("url", "")),
                    "title": j.get("title", ""),
                    "location": j.get("candidate_required_location", "Remote"),
                    "remote": True, "recruiter_email": extract_email(raw),
                    "description": strip_html(raw)})
    return out


def parse_arbeitnow(payload, keyword=""):
    kw = keyword.lower()
    out = []
    for j in payload.get("data", []):
        if kw and kw not in (j.get("title", "") + " " + " ".join(j.get("tags", []))).lower():
            continue
        raw = j.get("description", "")
        out.append({"source": "Arbeitnow", "source_url": j.get("url", ""),
                    "company": j.get("company_name", ""),
                    "website": extract_website(raw, j.get("url", "")),
                    "title": j.get("title", ""), "location": j.get("location", ""),
                    "remote": bool(j.get("remote")), "recruiter_email": extract_email(raw),
                    "description": strip_html(raw)})
    return out[:25]


def import_csv_text(text):
    rows = list(csv.DictReader(io.StringIO(text)))
    added = duplicates = 0
    for r in rows:
        if not (r.get("title") or "").strip():
            continue
        ok, _ = upsert_lead({"source": "Manual-CSV",
                             "source_url": r.get("source_url") or r.get("url", ""),
                             "company": r.get("company", ""), "website": r.get("website", ""),
                             "title": r.get("title", ""), "location": r.get("location", ""),
                             "remote": (r.get("remote", "") in ("1", "true", "True", "yes")),
                             "recruiter_name": r.get("recruiter_name", ""),
                             "recruiter_email": r.get("recruiter_email") or r.get("email", ""),
                             "description": r.get("description", "")})
        added += 1 if ok else 0
        duplicates += 0 if ok else 1
    return {"found": len(rows), "added": added, "duplicates": duplicates}


def ledger_decision(email, kind="initial", now=None):
    """Duplicate / Do-Not-Contact blocking with Day7/Day14 follow-up gating."""
    from datetime import timedelta
    now = now or datetime.now(timezone.utc)
    key = norm_email(email)
    if not key or "@" not in key:
        return "Invalid email"
    init_db()
    with db() as conn:
        if conn.execute("SELECT 1 FROM do_not_contact WHERE email_key=?", (key,)).fetchone():
            return "Do not contact"
        rows = conn.execute(
            "SELECT action, kind, created_at FROM outreach_log WHERE email_key=?", (key,)).fetchall()
    kinds = {}
    for r in rows:
        k = r["kind"] or ("initial" if r["action"] == "Sent" else r["action"])
        kinds.setdefault(k, r["created_at"])
        if r["action"] == "Do Not Contact":
            return "Do not contact"
    if kind == "initial":
        return "Already contacted" if "initial" in kinds else "Ready"
    if kind in ("followup7", "followup14"):
        if "initial" not in kinds:
            return "No original"
        if kind in kinds:
            return "Reminder already sent"
        days = 7 if kind == "followup7" else 14
        try:
            sent = datetime.strptime(kinds["initial"], "%Y-%m-%d %H:%M UTC").replace(tzinfo=timezone.utc)
        except ValueError:
            sent = datetime.fromisoformat(kinds["initial"])
            if sent.tzinfo is None:
                sent = sent.replace(tzinfo=timezone.utc)
        return "Waiting" if now < sent + timedelta(days=days) else "Ready"
    return "Unknown kind"


def record_outreach(lead_id, email, kind="initial", mode="simulate", now=None):
    decision = ledger_decision(email, kind, now)
    if decision != "Ready":
        return decision
    if mode == "live":
        send_via_smtp(email)  # raises unless env opt-in; body set by caller via draft
    init_db()
    with db() as conn:
        lead = conn.execute("SELECT company,title FROM leads WHERE id=?", (lead_id,)).fetchone()
        conn.execute(
            "INSERT INTO outreach_log (email_key, lead_id, company, title, action, created_at, kind, mode)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (norm_email(email), lead_id, lead["company"] if lead else "",
             lead["title"] if lead else "", "Sent", now_iso(), kind, mode))
    return "Recorded (simulate)" if mode == "simulate" else "Sent"


def send_via_smtp(to_addr, subject="", body=""):
    """Live send ONLY with POSTLENS_SMTP_LIVE=1 + SMTP env vars. Default: refuse."""
    if os.environ.get("POSTLENS_SMTP_LIVE") != "1":
        raise RuntimeError("Live SMTP disabled; set POSTLENS_SMTP_LIVE=1 to enable")
    import smtplib
    from email.message import EmailMessage
    msg = EmailMessage()
    msg["From"] = os.environ["POSTLENS_SMTP_USER"]
    msg["To"], msg["Subject"] = to_addr, subject
    msg.set_content(body)
    with smtplib.SMTP(os.environ["POSTLENS_SMTP_HOST"],
                      int(os.environ.get("POSTLENS_SMTP_PORT", "587"))) as s:
        s.starttls()
        s.login(os.environ["POSTLENS_SMTP_USER"], os.environ["POSTLENS_SMTP_PASSWORD"])
        s.send_message(msg)


@pro_bp.route("/api/import", methods=["POST"])
def api_import_csv():
    init_db()
    f = request.files.get("file")
    text = f.read().decode("utf-8-sig") if f else request.get_data(as_text=True)
    if not text.strip():
        return jsonify({"error": "Empty CSV"}), 400
    return jsonify(import_csv_text(text))


@pro_bp.route("/api/leads/<int:lead_id>/outreach", methods=["POST"])
def api_outreach(lead_id):
    init_db()
    d = request.get_json(silent=True) or {}
    kind, mode = d.get("kind", "initial"), d.get("mode", "simulate")
    with db() as conn:
        row = conn.execute("SELECT * FROM leads WHERE id=?", (lead_id,)).fetchone()
    if not row:
        return jsonify({"error": "Not found"}), 404
    email = norm_email(d.get("email") or row["recruiter_email"])
    try:
        result = record_outreach(lead_id, email, kind, mode)
    except RuntimeError as e:
        return jsonify({"error": str(e)}), 403
    code = 201 if result.startswith(("Recorded", "Sent")) else 409
    return jsonify({"ok": code == 201, "result": result, "mode": mode}), code


@pro_bp.route("/api/do-not-contact", methods=["POST"])
def api_do_not_contact():
    init_db()
    d = request.get_json(silent=True) or {}
    key = norm_email(d.get("email", ""))
    if not key:
        return jsonify({"error": "email required"}), 400
    with db() as conn:
        conn.execute("INSERT OR IGNORE INTO do_not_contact VALUES (?,?)", (key, now_iso()))
    return jsonify({"ok": True, "email": key})



PAGE_HTML = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>PostLens Pro — Live Outreach & Tailored CV</title>
<style>
  :root { --bg:#0b1220; --card:#111a2e; --border:#233252; --text:#e2e8f0; --muted:#94a3b8; --accent:#2dd4bf; --warn:#f59e0b; --bad:#f43f5e; }
  * { box-sizing:border-box; }
  body { margin:0; font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif; background:var(--bg); color:var(--text); }
  header { display:flex; align-items:center; justify-content:space-between; padding:14px 24px; border-bottom:1px solid var(--border); background:#0f172a; flex-wrap:wrap; gap:10px; }
  .brand { font-weight:700; font-size:18px; } .brand span { color:var(--accent); }
  .controls { display:flex; gap:8px; flex-wrap:wrap; align-items:center; }
  input, select, textarea { background:#0b1220; color:var(--text); border:1px solid var(--border); border-radius:8px; padding:8px 10px; font:inherit; font-size:13px; }
  button, .btn { background:var(--accent); color:#042f2e; border:0; border-radius:8px; padding:8px 12px; font-weight:600; font-size:13px; cursor:pointer; text-decoration:none; display:inline-block; }
  .btn-sec { background:#1e293b; color:var(--text); border:1px solid var(--border); }
  .btn-warn { background:#78350f; color:#fde68a; }
  main { display:grid; grid-template-columns:390px 1fr; gap:16px; padding:16px 24px; max-width:1400px; margin:0 auto; }
  @media (max-width:900px){ main { grid-template-columns:1fr; } }
  .panel { background:var(--card); border:1px solid var(--border); border-radius:12px; padding:14px; }
  .list { max-height:72vh; overflow:auto; display:flex; flex-direction:column; gap:8px; margin-top:10px; }
  .item { padding:10px; border:1px solid var(--border); border-radius:10px; cursor:pointer; background:#0d1526; }
  .item.active { border-color:var(--accent); background:#102238; }
  .badge { font-size:11px; padding:2px 7px; border-radius:99px; font-weight:600; display:inline-block; }
  .b-new { background:#0f3a3a; color:#5eead4; } .b-sent { background:#14532d; color:#86efac; }
  .b-dup { background:#4c0519; color:#fda4af; } .b-dnc { background:#451a03; color:#fdba74; }
  .grid2 { display:grid; grid-template-columns:1fr 1fr; gap:8px; }
  .muted { color:var(--muted); font-size:12px; }
  label { font-size:12px; color:var(--muted); display:block; margin:6px 0 3px; }
  textarea { width:100%; min-height:200px; line-height:1.45; }
  .toast { padding:8px 12px; border-radius:8px; background:#1e293b; border:1px solid var(--accent); font-size:13px; margin:0 24px; display:none; }
  a { color:var(--accent); }
  details { margin-top:10px; }
</style>
</head>
<body>
<header>
  <div class="brand">Post<span>Lens</span> Pro <span class="muted">Live Leads · Tailored CV · Duplicate Guard</span></div>
  <div class="controls">
    <input id="kw" value="python" placeholder="Keyword (e.g. python, ai, intern)" style="width:180px">
    <select id="src"><option value="all">Remotive + Arbeitnow</option><option value="remotive">Remotive</option><option value="arbeitnow">Arbeitnow</option></select>
    <button onclick="fetchLive()">Fetch Live Leads</button>
    <a class="btn btn-sec" href="/pro/api/export.csv">Export CSV</a>
  </div>
</header>
<div id="toast" class="toast"></div>
<main>
  <div class="panel">
    <input id="search" placeholder="Filter company, role, email, status..." style="width:100%" oninput="renderList()">
    <details>
      <summary class="muted" style="cursor:pointer">+ Add Manual Lead (LinkedIn / Career Page)</summary>
      <div class="grid2" style="margin-top:8px">
        <input id="m_co" placeholder="Company *">
        <input id="m_title" placeholder="Role Title *">
        <input id="m_web" placeholder="Company Website">
        <input id="m_url" placeholder="Job Posting URL">
        <input id="m_rname" placeholder="Recruiter Name">
        <input id="m_remail" placeholder="Recruiter Email">
      </div>
      <input id="m_loc" placeholder="Location (e.g. Hyderabad / Remote)" style="width:100%;margin-top:8px">
      <textarea id="m_desc" placeholder="Paste job description here..." style="min-height:80px;margin-top:8px"></textarea>
      <button style="margin-top:8px;width:100%" onclick="addManual()">Save Lead</button>
    </details>
    <div id="list" class="list"></div>
  </div>
  <div class="panel" id="detail">
    <p class="muted">Click <strong>Fetch Live Leads</strong> to pull real-time job openings from Remotive and Arbeitnow, or add a manual lead on the left.</p>
  </div>
</main>
<script>
let leads = [], activeId = null;
function toast(msg, warn=false){
  const el = document.getElementById('toast');
  el.textContent = msg; el.style.display='block';
  el.style.borderColor = warn ? '#f43f5e' : '#2dd4bf';
  setTimeout(()=>el.style.display='none', 4500);
}
function badgeClass(s){
  if(s==='Sent') return 'b-sent';
  if(s==='Duplicate Email') return 'b-dup';
  if(s==='Do Not Contact') return 'b-dnc';
  return 'b-new';
}
async function loadLeads(){
  const res = await fetch('/pro/api/leads');
  leads = await res.json();
  renderList();
  if(!activeId && leads.length) selectLead(leads[0].id);
  else if(activeId){ const f = leads.find(x=>x.id===activeId); if(f) renderDetail(f); }
}
function renderList(){
  const q = document.getElementById('search').value.toLowerCase();
  const box = document.getElementById('list');
  const filtered = leads.filter(l => !q || (l.company+' '+l.title+' '+l.recruiter_email+' '+l.status).toLowerCase().includes(q));
  box.innerHTML = filtered.length ? filtered.map(l => `
    <div class="item ${l.id===activeId?'active':''}" onclick="selectLead(${l.id})">
      <div style="display:flex;justify-content:space-between;gap:6px">
        <strong>${l.title}</strong>
        <span class="badge ${badgeClass(l.status)}">${l.status}</span>
      </div>
      <div class="muted">${l.company} · ${l.location||'Remote'} · ${l.source}</div>
      ${l.recruiter_email ? `<div class="muted">✉ ${l.recruiter_email}</div>` : `<div class="muted">No email found yet (edit to add)</div>`}
    </div>`).join('') : '<p class="muted">No leads yet.</p>';
}
function selectLead(id){
  activeId = id; renderList();
  const l = leads.find(x=>x.id===id); if(l) renderDetail(l);
}
function renderDetail(l){
  const mailto = l.recruiter_email ? `mailto:${encodeURIComponent(l.recruiter_email)}?subject=${encodeURIComponent('Application for '+l.title)}` : '#';
  document.getElementById('detail').innerHTML = `
    <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:10px;flex-wrap:wrap">
      <div>
        <h2 style="margin:0 0 4px">${l.title}</h2>
        <div class="muted">${l.company} · ${l.location||'Remote'} · Source: <a href="${l.source_url}" target="_blank" rel="noopener">${l.source} ↗</a></div>
        ${l.matched_skills ? `<div class="muted" style="margin-top:4px">Matched skills: <strong style="color:#5eead4">${l.matched_skills}</strong></div>` : ''}
      </div>
      <div class="controls">
        <a class="btn" href="/pro/api/cv/${l.id}.pdf">Download Tailored CV (PDF)</a>
        <button class="btn-sec" onclick="deleteLead(${l.id})">Delete</button>
      </div>
    </div>
    ${l.is_duplicate_email ? '<div style="margin-top:10px;padding:8px 10px;border-radius:8px;background:#4c0519;color:#fda4af;font-size:13px">Duplicate email detected — this recruiter email already exists on another lead or in the sent ledger.</div>' : ''}
    <div class="grid2" style="margin-top:10px">
      <div><label>Recruiter Name</label><input id="e_rname" value="${(l.recruiter_name||'').replace(/"/g,'&quot;')}" style="width:100%"></div>
      <div><label>Recruiter Email</label><input id="e_remail" value="${(l.recruiter_email||'').replace(/"/g,'&quot;')}" placeholder="recruiter@company.com" style="width:100%"></div>
      <div><label>Company Website</label><input id="e_web" value="${(l.website||'').replace(/"/g,'&quot;')}" style="width:100%"></div>
      <div><label>Status</label>
        <select id="e_status" style="width:100%">
          ${['New','Drafted','Sent','Replied','Do Not Contact','Duplicate Email'].map(s=>`<option ${l.status===s?'selected':''}>${s}</option>`).join('')}
        </select>
      </div>
    </div>
    <label style="margin-top:12px">Custom Email Draft</label>
    <textarea id="e_draft">${l.email_draft||''}</textarea>
    <div class="controls" style="margin-top:10px">
      <button onclick="saveLead(${l.id}, false)">Save Changes</button>
      <button class="btn-sec" onclick="saveLead(${l.id}, true)">Regenerate Draft</button>
      <button class="btn-sec" onclick="copyDraft()">Copy Draft</button>
      ${l.recruiter_email ? `<a class="btn btn-sec" href="${mailto}">Open in Mail</a>` : ''}
      <button class="btn-warn" onclick="markStatus(${l.id}, 'Sent')">Mark Sent (Lock Duplicate)</button>
    </div>
    <details>
      <summary class="muted" style="cursor:pointer">View Job Description</summary>
      <pre style="white-space:pre-wrap;font-size:12px;color:#cbd5e1;max-height:240px;overflow:auto;background:#0b1220;padding:10px;border-radius:8px">${(l.description||'').replace(/</g,'&lt;')}</pre>
    </details>`;
}
async function fetchLive(){
  toast('Fetching live jobs from Remotive & Arbeitnow...');
  const res = await fetch('/pro/api/fetch', {
    method:'POST', headers:{'Content-Type':'application/json'},
    body: JSON.stringify({keyword: document.getElementById('kw').value, source: document.getElementById('src').value})
  });
  const d = await res.json();
  toast(`Added ${d.added} new leads (${d.skipped_duplicates} duplicates skipped).` + (d.errors.length?' Errors: '+d.errors.join('; '):''), d.errors.length>0);
  loadLeads();
}
async function addManual(){
  const res = await fetch('/pro/api/leads', {
    method:'POST', headers:{'Content-Type':'application/json'},
    body: JSON.stringify({
      company: m_co.value, title: m_title.value, website: m_web.value,
      source_url: m_url.value, recruiter_name: m_rname.value, recruiter_email: m_remail.value,
      location: m_loc.value, description: m_desc.value
    })
  });
  if(res.ok){ toast('Manual lead added.'); loadLeads(); }
  else toast('Duplicate URL already exists.', true);
}
async function saveLead(id, regen){
  const res = await fetch(`/pro/api/leads/${id}`, {
    method:'PATCH', headers:{'Content-Type':'application/json'},
    body: JSON.stringify({
      recruiter_name: e_rname.value, recruiter_email: e_remail.value,
      website: e_web.value, status: e_status.value, email_draft: e_draft.value,
      regenerate_draft: regen
    })
  });
  const d = await res.json();
  if(!res.ok) toast(d.error || 'Error saving', true);
  else toast(d.is_duplicate_email ? 'Saved (warning: duplicate email detected).' : 'Saved!');
  loadLeads();
}
async function markStatus(id, st){
  e_status.value = st;
  await saveLead(id, false);
}
async function deleteLead(id){
  await fetch(`/pro/api/leads/${id}`, {method:'DELETE'});
  activeId = null; loadLeads();
}
function copyDraft(){
  navigator.clipboard.writeText(document.getElementById('e_draft').value);
  toast('Email draft copied to clipboard.');
}
loadLeads();
</script>
</body>
</html>
"""


@pro_bp.route("/")
def index():
    return render_template_string(PAGE_HTML)


def create_standalone_app():
    standalone = Flask(__name__)
    standalone.register_blueprint(pro_bp)
    standalone.add_url_rule("/", endpoint="root", view_func=lambda: redirect("/pro/"))
    return standalone


if __name__ == "__main__":
    init_db()
    port = int(os.environ.get("PORT", "5050"))
    print(f"PostLens Pro running at http://127.0.0.1:{port}/pro/ (Press Ctrl+C to stop)")
    if os.environ.get("POSTLENS_NO_BROWSER") != "1":
        webbrowser.open(f"http://127.0.0.1:{port}/pro/")
    create_standalone_app().run(host="127.0.0.1", port=port, debug=False)
