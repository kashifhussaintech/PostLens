"""PostLens Pro (user-provided base, merged into unified app as /pro blueprint).
Free-only public no-key job APIs (Remotive, Arbeitnow, RemoteOK, Jobicy,
Himalayas, Greenhouse/Lever/Ashby public company boards), SQLite, reportlab.
LinkedIn/Naukri/Indeed/Unstop are manual-only (search links + paste/CSV import);
they are never scraped. SMTP live send only via env opt-in; default simulate.
Never invents leads/emails.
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
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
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
        lead_cols = [r[1] for r in conn.execute("PRAGMA table_info(leads)")]
        for col in ("category", "categories", "country", "remote_scope"):
            if col not in lead_cols:
                conn.execute(f"ALTER TABLE leads ADD COLUMN {col} TEXT DEFAULT ''")
        cols = [r[1] for r in conn.execute("PRAGMA table_info(outreach_log)")]
        for col in ("kind", "mode", "message_id", "in_reply_to", "subject"):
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
        # Backfill category/location flags for rows created before taxonomy.
        try:
            rows = conn.execute(
                "SELECT id,title,description,location,remote,category FROM leads "
                "WHERE category IS NULL OR category=''").fetchall()
            for r in rows:
                cats = classify_lead(r["title"], r["description"], r["location"], r["remote"])
                country, scope = parse_location(r["location"], r["remote"])
                conn.execute(
                    "UPDATE leads SET category=?, categories=?, country=?, remote_scope=? WHERE id=?",
                    (cats[0] if cats else "", ",".join(cats), country, scope, r["id"]))
        except NameError:
            pass  # classify_lead defined later in module; next init_db() backfills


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
        if any(skip in u.lower() for skip in ("remotive.com", "arbeitnow.com", "remoteok.com", "jobicy.com", "himalayas.app",
             "greenhouse.io", "lever.co", "ashbyhq.com", "w3.org", ".png", ".jpg", ".svg")):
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
    hook = jd_hook_sentence(lead.get("description", ""), profile) if "jd_hook_sentence" in globals() else ""
    links = " | ".join(x for x in (profile.get("github"), profile.get("linkedin")) if x)
    return (
        f"Subject: Application for {lead['title']} — {profile['name']}\n\n"
        f"Hi {first},\n\n"
        f"I came across the {lead['title']} opening at {lead['company']} ({lead['location'] or 'Remote'}) "
        f"and would love to be considered.\n\n"
        f"My background aligns closely with {skill_line}. "
        f"{(hook + ' ') if hook else ''}Recently, I worked on {project}\n\n"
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
    cats = data.get("categories") or classify_lead(
        data.get("title", ""), data.get("description", ""),
        data.get("location", ""), data.get("remote"))
    if isinstance(cats, str):
        cats = [c.strip() for c in cats.split(",") if c.strip()]
    category = data.get("category") or (cats[0] if cats else "")
    if category and category not in cats:
        cats = [category] + cats
    country, remote_scope = parse_location(data.get("location", ""), data.get("remote"))
    country = data.get("country") or country
    remote_scope = data.get("remote_scope") or remote_scope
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

        exists = conn.execute("SELECT id,category FROM leads WHERE source_key = ?", (source_key,)).fetchone()
        if exists:
            if not exists["category"] and category:
                conn.execute(
                    "UPDATE leads SET category=?, categories=?, country=?, remote_scope=? WHERE id=?",
                    (category, ",".join(cats), country, remote_scope, exists["id"]))
            return False, "duplicate_url"

        draft = build_email_draft(
            profile,
            {
                "recruiter_name": data.get("recruiter_name", ""),
                "title": data.get("title", ""),
                "company": data.get("company", ""),
                "location": data.get("location", ""),
                "matched_skills": ", ".join(matched),
                "description": data.get("description", ""),
            },
        )
        conn.execute(
            """
            INSERT INTO leads (
                source, source_url, source_key, company, website, title, location, remote,
                recruiter_name, recruiter_email, email_key, description, matched_skills,
                status, is_duplicate_email, email_draft, created_at,
                category, categories, country, remote_scope
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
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
                category,
                ",".join(cats),
                country,
                remote_scope,
            ),
        )
    return True, "added"


def fetch_json(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": "PostLensPro/1.0 (Local Internship Tool)"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


@pro_bp.route("/api/fetch", methods=["POST"])
def api_fetch():
    """Live fetch from free no-key APIs, category-aware, deduped in SQLite.

    Body: {"keyword": "...", "source": "all|remotive|arbeitnow|remoteok|"
    "jobicy|himalayas|greenhouse|lever|ashby (comma list ok)",
    "category": "all|<slug>|<label>"}  Default category=all fetches every
    category across all legitimate sources. LinkedIn/Naukri/Indeed/Unstop
    are manual-only and never fetched/scraped here.
    """
    body = request.get_json(silent=True) or {}
    keyword = (body.get("keyword") or "").strip()
    source = (body.get("source") or "all").strip().lower()
    category = normalize_category(body.get("category") or "all")
    if category is None:
        return jsonify({"error": f"Unknown category; use all or one of {list(CATEGORIES)}"}), 400
    if source != "all" and not any(x.strip() in FETCH_SOURCES for x in source.split(",")):
        return jsonify({"error": f"Unknown source; use all or one of {list(FETCH_SOURCES)}. "
                                 "LinkedIn/Naukri/Indeed/Unstop are manual-only."}), 400
    plan = build_fetch_plan(keyword, source, category)
    pool, errors = [], []
    fetched_by_source = Counter()

    def run(task):
        label, base, url, parser = task
        return label, base, parser(fetch_json(url))

    with ThreadPoolExecutor(max_workers=8) as ex:
        futures = {ex.submit(run, t): t for t in plan}
        for fut in as_completed(futures):
            label, base = futures[fut][0], futures[fut][1]
            try:
                _, _, leads = fut.result()
            except Exception as e:
                errors.append(f"{label}: {e}")
                continue
            fetched_by_source[base] += len(leads)
            pool.extend(leads)
            with db() as conn:
                conn.execute(
                    "INSERT OR REPLACE INTO fetch_meta (source, last_fetch, count) VALUES (?,?,?)",
                    (label, now_iso(), len(leads)))

    # Score, classify, dedupe in-memory, then select top per category so
    # every requested category gets records when the pool contains any.
    seen, scored = set(), []
    irrelevant = strict_rejected = 0
    for lead in pool:
        key = norm_url(lead.get("source_url", "")) or f"{lead.get('company','')}|{lead.get('title','')}"
        if key in seen or not lead.get("title"):
            continue
        seen.add(key)
        if strict_filter_reason(lead):
            strict_rejected += 1
            continue
        cats = classify_lead(lead["title"], lead["description"],
                             lead["location"], lead["remote"])
        score = relevance_score(lead["title"], lead["description"],
                                lead["location"], lead["remote"])
        if category != "all" and category not in cats:
            irrelevant += 1
            continue
        threshold = 30 if cats else 50
        if score < threshold:
            irrelevant += 1
            continue
        lead = {**lead, "categories": cats, "category": cats[0] if cats else ""}
        scored.append((score, lead))
    scored.sort(key=lambda x: -x[0])

    selected, selected_keys = [], set()
    wanted_cats = list(CATEGORIES) if category == "all" else [category]
    per_category_cap = 20
    for cat in wanted_cats:
        candidates = [lead for score, lead in scored if cat in lead["categories"]]
        # First pass caps any single source so aggregators (Remotive etc.)
        # are not crowded out by large company boards; second pass fills.
        for source_cap in (7, per_category_cap):
            n = sum(1 for lead in selected if cat in lead["categories"])
            per_source = Counter(lead["source"] for lead in selected
                                 if cat in lead["categories"])
            for lead in candidates:
                if n >= per_category_cap:
                    break
                key = norm_url(lead["source_url"])
                if key in selected_keys or per_source[lead["source"]] >= source_cap:
                    continue
                selected.append(lead)
                selected_keys.add(key)
                per_source[lead["source"]] += 1
                n += 1
    if category == "all" and keyword:
        for score, lead in scored:
            if len(selected) >= 250:
                break
            key = norm_url(lead["source_url"])
            if key not in selected_keys:
                selected.append(lead)
                selected_keys.add(key)

    added = skipped = 0
    added_by_source, added_by_category = Counter(), Counter()
    for lead in selected:
        ok, _ = upsert_lead(lead)
        if ok:
            added += 1
            added_by_source[lead["source"]] += 1
            for c in lead["categories"]:
                added_by_category[c] += 1
        else:
            skipped += 1
    # Category coverage in DB after fetch (added may be 0 on re-fetch/dedupe)
    with db() as conn:
        rows = conn.execute("SELECT categories FROM leads").fetchall()
    db_by_category = Counter()
    for r in rows:
        for c in (r["categories"] or "").split(","):
            if c:
                db_by_category[c] += 1
    return jsonify({
        "added": added, "skipped_duplicates": skipped,
        "skipped_irrelevant": irrelevant, "strict_rejected": strict_rejected,
        "errors": errors,
        "category": category, "source": source,
        "fetched_by_source": dict(fetched_by_source),
        "added_by_source": dict(added_by_source),
        "added_by_category": {c: added_by_category.get(c, 0) for c in wanted_cats},
        "db_by_category": {c: db_by_category.get(c, 0) for c in CATEGORIES},
        "selected": len(selected),
    })


@pro_bp.route("/api/leads", methods=["GET", "POST"])
def api_leads():
    if request.method == "POST":
        d = request.get_json(silent=True) or {}
        desc = d.get("description", "")
        ok, msg = upsert_lead(
            {
                "source": d.get("source") or "Manual",
                "source_url": d.get("source_url", ""),
                "company": d.get("company", ""),
                "website": d.get("website", "") or extract_website(desc, d.get("source_url", "")),
                "title": d.get("title", ""),
                "location": d.get("location", ""),
                "remote": bool(d.get("remote")),
                "recruiter_name": d.get("recruiter_name", ""),
                "recruiter_email": d.get("recruiter_email", "") or extract_email(desc),
                "description": desc,
                "category": d.get("category", ""),
            }
        )
        return jsonify({"ok": ok, "result": msg}), (201 if ok else 409)

    q = (request.args.get("q") or "").strip().lower()
    cat = normalize_category(request.args.get("category") or "all")
    src = (request.args.get("source") or "").strip().lower()
    region = (request.args.get("region") or "").strip().lower()
    with db() as conn:
        rows = conn.execute("SELECT * FROM leads ORDER BY id DESC").fetchall()
    out = [dict(r) for r in rows]
    for r in out:
        r["regions"] = sorted(region_flags(r))
    if q:
        out = [r for r in out if q in (
            r["company"] + " " + r["title"] + " " + r["recruiter_email"] + " " +
            r["status"] + " " + (r.get("category") or "")).lower()]
    if cat and cat != "all":
        out = [r for r in out if cat in (r.get("categories") or "").split(",")]
    if src and src != "all":
        out = [r for r in out if r["source"].lower() == src]
    if region and region != "all":
        out = [r for r in out if region in r["regions"]]
    return jsonify(out)


@pro_bp.route("/api/stats")
def api_stats():
    with db() as conn:
        rows = [dict(r) for r in conn.execute("SELECT * FROM leads").fetchall()]
        meta = [dict(r) for r in conn.execute(
            "SELECT * FROM fetch_meta ORDER BY source").fetchall()]
    by_category, by_source, by_region = Counter(), Counter(), Counter()
    for r in rows:
        by_source[r["source"]] += 1
        for c in (r.get("categories") or "").split(","):
            if c:
                by_category[c] += 1
        for f in region_flags(r):
            by_region[f] += 1
    with db() as conn:
        log = [dict(r) for r in conn.execute(
            "SELECT o.*, l.category AS lead_category, l.source AS lead_source "
            "FROM outreach_log o LEFT JOIN leads l ON l.id=o.lead_id").fetchall()]
    outreach = {"sent": 0, "replied": 0, "followups": 0,
                "by_category": {}, "by_source": {}}
    for r in log:
        kind = r.get("kind") or ""
        bucket = None
        if r["action"] == "Replied":
            bucket = "replied"
        elif r["action"] == "Sent" and kind in ("followup7", "followup14"):
            bucket = "followups"
        elif r["action"] == "Sent":
            bucket = "sent"
        if not bucket:
            continue
        outreach[bucket] += 1
        for dim, key in (("by_category", r.get("lead_category") or "uncategorized"),
                         ("by_source", r.get("lead_source") or "unknown")):
            outreach[dim].setdefault(key, {"sent": 0, "replied": 0, "followups": 0})
            outreach[dim][key][bucket] += 1
    outreach["replied"] += sum(1 for r in rows if r["status"] == "Replied"
                                and not any(x["lead_id"] == r["id"] and x["action"] == "Replied" for x in log))
    return jsonify({
        "total": len(rows),
        "outreach": outreach,
        "by_category": {c: {"label": CATEGORIES[c]["label"], "count": by_category.get(c, 0)}
                        for c in CATEGORIES},
        "by_source": dict(by_source),
        "by_region": {k: by_region.get(k, 0) for k in ("india", "remote", "us", "worldwide")},
        "fetch_meta": meta,
        "manual_sites": list(MANUAL_SITES),
    })


@pro_bp.route("/api/categories")
def api_categories():
    return jsonify({slug: meta for slug, meta in CATEGORIES.items()})


@pro_bp.route("/api/search-links")
def api_search_links():
    """Manual-only career-site search links (LinkedIn/Naukri/Indeed/Unstop)."""
    cat = request.args.get("category") or "all"
    if normalize_category(cat) is None:
        return jsonify({"error": "Unknown category"}), 400
    return jsonify({"manual_only": True,
                    "note": "These sites are not scraped; open the search, then "
                            "paste-a-posting or CSV-import the leads you choose.",
                    "categories": manual_search_links(cat)})


@pro_bp.route("/api/leads/paste", methods=["POST"])
def api_paste_lead():
    """Paste-a-posting quick-add for manual sites (LinkedIn/Naukri/Indeed/Unstop)."""
    d = request.get_json(silent=True) or {}
    site = (d.get("site") or "Manual").strip()
    if site not in MANUAL_SITES:
        site = "Manual"
    title = (d.get("title") or "").strip()
    company = (d.get("company") or "").strip()
    desc = d.get("description") or ""
    if not title or not company:
        return jsonify({"error": "title and company are required"}), 400
    ok, msg = upsert_lead({
        "source": f"Manual-{site}",
        "source_url": d.get("source_url") or d.get("url", ""),
        "company": company,
        "website": d.get("website", "") or extract_website(desc, d.get("source_url", "")),
        "title": title,
        "location": d.get("location", ""),
        "remote": bool(d.get("remote")) or "remote" in (d.get("location", "").lower()),
        "recruiter_name": d.get("recruiter_name", ""),
        "recruiter_email": d.get("recruiter_email", "") or extract_email(desc),
        "description": desc,
        "category": d.get("category", ""),
    })
    return jsonify({"ok": ok, "result": msg, "source": f"Manual-{site}"}), (201 if ok else 409)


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
    w.writerow(["ID", "Source", "Category", "Categories", "Company", "Website", "Title", "Location", "Country", "Remote Scope", "Recruiter Name", "Recruiter Email", "Status", "Duplicate Email", "Matched Skills", "Source URL"])
    for r in rows:
        w.writerow([r["id"], r["source"], r["category"], r["categories"], r["company"], r["website"], r["title"], r["location"], r["country"], r["remote_scope"], r["recruiter_name"], r["recruiter_email"], r["status"], "Yes" if r["is_duplicate_email"] else "No", r["matched_skills"], r["source_url"]])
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


# ---------------------------------------------------------------------------
# Categories, location parsing, legitimate free sources, manual career sites
# ---------------------------------------------------------------------------
# slug -> label, search query (for APIs + manual site links), preferred location
CATEGORIES = {
    "ai-ml-intern": {"label": "AI/ML Intern", "query": "machine learning intern", "location": "India"},
    "genai-intern": {"label": "GenAI Intern", "query": "generative ai intern", "location": "India"},
    "data-science-intern": {"label": "Data Science Intern", "query": "data science intern", "location": "India"},
    "swe-intern": {"label": "SWE Intern", "query": "software engineering intern", "location": "India"},
    "ai-ml-engineer": {"label": "AI/ML Engineer", "query": "machine learning engineer", "location": "Remote"},
    "data-scientist": {"label": "Data Scientist", "query": "data scientist", "location": "Remote"},
    "software-engineer": {"label": "Software Engineer", "query": "software engineer python", "location": "Remote"},
    "remote-us": {"label": "Remote-US", "query": "software engineer", "location": "United States"},
    "india": {"label": "India", "query": "software engineer intern", "location": "India"},
}
CATEGORY_LABELS = {v["label"]: k for k, v in CATEGORIES.items()}

# Public company boards verified live (HTTP 200) on 2026-12-29. Only boards
# that actually returned jobs are listed; 404 boards were dropped.
GREENHOUSE_BOARDS = [
    ("anthropic", "Anthropic"), ("scaleai", "Scale AI"), ("databricks", "Databricks"),
    ("figma", "Figma"), ("stripe", "Stripe"), ("airbnb", "Airbnb"),
    ("coinbase", "Coinbase"), ("robinhood", "Robinhood"), ("reddit", "Reddit"),
    ("pinterest", "Pinterest"), ("lyft", "Lyft"), ("instacart", "Instacart"),
    ("brex", "Brex"), ("mercury", "Mercury"), ("gusto", "Gusto"),
    ("asana", "Asana"), ("dropbox", "Dropbox"), ("twilio", "Twilio"),
    ("vercel", "Vercel"), ("fivetran", "Fivetran"),
]
LEVER_BOARDS = [
    ("palantir", "Palantir"), ("anchorage", "Anchorage Digital"),
    ("outreach", "Outreach"), ("cred", "CRED"),
]
ASHBY_BOARDS = [
    ("openai", "OpenAI"), ("perplexity", "Perplexity"), ("cohere", "Cohere"),
    ("langchain", "LangChain"), ("modal", "Modal"), ("elevenlabs", "ElevenLabs"),
    ("notion", "Notion"), ("ramp", "Ramp"), ("snowflake", "Snowflake"),
    ("sierra", "Sierra"), ("harvey", "Harvey"), ("linear", "Linear"),
    ("pinecone", "Pinecone"), ("airbyte", "Airbyte"), ("runway", "Runway"),
]
FETCH_SOURCES = ("remotive", "arbeitnow", "remoteok", "jobicy", "himalayas",
                 "greenhouse", "lever", "ashby")
MANUAL_SITES = ("LinkedIn", "Naukri", "Indeed", "Unstop")

_INDIA_HINTS = ("india", "hyderabad", "bangalore", "bengaluru", "pune", "mumbai",
                "delhi", "gurgaon", "gurugram", "noida", "chennai", "kolkata",
                "ahmedabad", "jaipur", "kochi", "coimbatore", "indore")
_US_HINTS = ("united states", "usa", "u.s.", "us only", "remote - us", "remote-us",
             "remote (us", "us remote", "north america", "san francisco", "new york",
             "seattle", "austin", "boston", "los angeles", "chicago", "denver",
             "atlanta", "menlo park", "mountain view", "palo alto", "sunnyvale",
             "redmond", "bellevue", "san jose", "san diego", "portland, or",
             "washington, dc", "dallas", "houston", "phoenix", "miami", "nashville")
_US_STATE_RE = re.compile(r",\s*(CA|NY|WA|TX|MA|IL|CO|GA|OR|AZ|FL|NC|VA|PA|OH|MI|MN|UT|NV|NJ|CT|MD|DC)\b")
_COUNTRIES = ("canada", "united kingdom", "uk", "germany", "france", "netherlands",
              "ireland", "spain", "portugal", "poland", "singapore", "japan",
              "australia", "brazil", "mexico", "israel", "uae", "dubai", "sweden",
              "switzerland", "italy", "south korea", "korea", "china", "taiwan",
              "indonesia", "vietnam", "philippines", "thailand", "malaysia",
              "south africa", "nigeria", "kenya", "egypt", "turkey", "romania",
              "ukraine", "argentina", "colombia", "chile", "peru", "new zealand")


def parse_location(location, remote=False):
    """Return (country, remote_scope) flags from a free-text location."""
    loc = (location or "").strip()
    low = loc.lower()
    is_remote = bool(remote) or "remote" in low or "worldwide" in low or "anywhere" in low
    if any(h in low for h in _INDIA_HINTS):
        return "India", ("Remote (India)" if is_remote else "India")
    if "worldwide" in low or "anywhere" in low or "global" in low:
        return "Worldwide", "Worldwide"
    if any(h in low for h in _US_HINTS) or _US_STATE_RE.search(loc):
        return "United States", ("Remote (US)" if is_remote else "United States")
    for c in _COUNTRIES:
        if re.search(r"\b" + re.escape(c) + r"\b", low):
            return c.title(), ("Remote" if is_remote else c.title())
    if is_remote:
        return "", "Remote"
    return "", loc


def region_flags(lead):
    """Filter chips a lead belongs to: india / remote / us / worldwide."""
    loc = (lead.get("location") or "").lower()
    country = (lead.get("country") or "")
    scope = (lead.get("remote_scope") or "")
    flags = set()
    if country == "India" or any(h in loc for h in _INDIA_HINTS):
        flags.add("india")
    if lead.get("remote") or "remote" in loc or "remote" in scope.lower() \
            or country == "Worldwide":
        flags.add("remote")
    if country == "United States" or "us)" in scope.lower():
        flags.add("us")
    if country == "Worldwide" or "worldwide" in loc or "anywhere" in loc:
        flags.add("worldwide")
    return flags


def classify_lead(title, description="", location="", remote=False):
    """Category slugs a lead belongs to (title-weighted, intern = title only).

    Description signals only count for technical titles, so e.g. an SDR or
    design intern at an AI company is not mislabelled AI/GenAI intern.
    India/Remote-US are only added to leads with a real role category.
    """
    t = (title or "").lower()
    desc = (description or "").lower()
    cats = []
    intern = bool(re.search(r"\b(intern|internship|co-?op)\b", t))
    excluded = any(k in t for k in (
        "sales", "sdr", "account executive", "marketing", "design", "recruit",
        "human resources", "hr business", "finance", "accounting", "legal",
        "customer success", "customer support", "operations manager",
        "business operations", "strategic projects", "program manager",
        "product manager", "project manager"))
    technical = any(k in t for k in (
        "engineer", "developer", "data", "research", "scientist", "analytics",
        "software", "machine learning", "artificial intelligence", "technical",
        "python", "backend", "frontend", "full stack", "full-stack", "platform",
        "infrastructure", "automation")) or bool(re.search(r"\b(ai|ml|llm|sde)\b", t))

    def signal(terms, title_only=False):
        if any(k in t for k in terms):
            return True
        return (not title_only) and technical and not excluded \
            and any(k in desc for k in terms)

    genai = signal(("generative ai", "genai", "gen ai", "llm",
                    "large language model", "prompt engineer", "agentic")) \
        or (technical and not excluded and "ai agent" in desc)
    aiml = genai or signal(("machine learning", "deep learning", "computer vision",
                            "artificial intelligence", "applied scientist",
                            "research engineer", "nlp")) \
        or bool(re.search(r"\b(ai|ml)\b", t))
    ds = signal(("data science", "data scientist", "data analyst",
                 "analytics engineer", "data analytics"))
    swe = any(k in t for k in (
        "software engineer", "software developer", "software engineering",
        "backend", "back-end", "full stack", "full-stack", "fullstack",
        "frontend", "front-end", "developer", "sde", "platform engineer",
        "systems engineer", "infrastructure engineer", "devops", "python engineer"))
    if intern:
        if not excluded:
            if genai:
                cats.append("genai-intern")
            if aiml:
                cats.append("ai-ml-intern")
            if ds:
                cats.append("data-science-intern")
            if swe or (technical and not cats):
                cats.append("swe-intern")
    elif not excluded:
        aiml_title = signal(("machine learning", "deep learning", "computer vision",
                             "artificial intelligence", "applied scientist",
                             "research engineer", "generative ai", "genai", "llm",
                             "nlp"), title_only=True) or bool(re.search(r"\b(ai|ml)\b", t))
        if aiml_title or (aiml and any(k in t for k in ("data", "research", "applied"))):
            cats.append("ai-ml-engineer")
        if ds and any(k in t for k in ("data scientist", "data science",
                                       "data analyst", "analytics")):
            cats.append("data-scientist")
        if swe:
            cats.append("software-engineer")
    if cats:
        country, scope = parse_location(location, remote)
        flags = region_flags({"location": location, "remote": remote,
                              "country": country, "remote_scope": scope})
        if "remote" in flags and "us" in flags:
            cats.append("remote-us")
        if "india" in flags:
            cats.append("india")
    return [c for c in CATEGORIES if c in cats]


def normalize_category(value):
    v = (value or "").strip().lower()
    if v in ("", "all"):
        return "all"
    if v in CATEGORIES:
        return v
    for slug, meta in CATEGORIES.items():
        if v == meta["label"].lower():
            return slug
    return None


def manual_search_links(category="all"):
    """Prefilled search deep links for manual-only career sites.

    LinkedIn/Naukri/Indeed/Unstop are NOT scraped (ToS); these links open the
    site's own search in the user's browser, then paste/CSV import adds leads.
    """
    cat = normalize_category(category)
    slugs = list(CATEGORIES) if cat == "all" else ([cat] if cat else [])
    out = {}
    for slug in slugs:
        meta = CATEGORIES[slug]
        q, loc = meta["query"], meta["location"]
        qq, ll = urllib.parse.quote_plus(q), urllib.parse.quote_plus(loc)
        naukri_slug = re.sub(r"[^a-z0-9]+", "-", q.lower()).strip("-")
        indeed_host = "in.indeed.com" if loc == "India" else "www.indeed.com"
        links = {
            "LinkedIn": f"https://www.linkedin.com/jobs/search/?keywords={qq}&location={ll}&f_TPR=r604800",
            "Naukri": f"https://www.naukri.com/{naukri_slug}-jobs?k={qq}",
            "Indeed": f"https://{indeed_host}/jobs?q={qq}&l={ll}&fromage=7",
            "Unstop": f"https://unstop.com/opportunities?search={qq}",
        }
        if slug == "remote-us":
            links["LinkedIn"] += "&f_WT=2"
        out[slug] = {"label": meta["label"], "query": q, "location": loc, "links": links}
    return out


def _lead(source, url, company, title, location, remote, raw_desc, website=""):
    raw_desc = raw_desc or ""
    return {"source": source, "source_url": url or "", "company": company or "",
            "website": website or extract_website(raw_desc, url or ""),
            "title": title or "", "location": location or "",
            "remote": bool(remote), "recruiter_email": extract_email(raw_desc),
            "description": strip_html(raw_desc)}


def parse_remotive(payload):
    if not isinstance(payload, dict):
        return []
    out = []
    for j in payload.get("jobs", []) or []:
        out.append(_lead("Remotive", j.get("url", ""), j.get("company_name", ""),
                         j.get("title", ""),
                         j.get("candidate_required_location", "Remote"), True,
                         j.get("description", "")))
    return out


def parse_arbeitnow(payload, keyword=""):
    if not isinstance(payload, dict):
        return []
    out = []
    for j in payload.get("data", []) or []:
        out.append(_lead("Arbeitnow", j.get("url", ""), j.get("company_name", ""),
                         j.get("title", ""), j.get("location", ""),
                         bool(j.get("remote")), j.get("description", "")))
    return out


def parse_remoteok(payload):
    if not isinstance(payload, list):
        return []
    out = []
    for j in payload:
        if not isinstance(j, dict) or not j.get("position"):
            continue  # first element is the legal/terms notice
        desc = (j.get("description", "") or "") + " Tags: " + ", ".join(j.get("tags", []) or [])
        out.append(_lead("RemoteOK", j.get("url", ""), j.get("company", ""),
                         j.get("position", ""), j.get("location", "") or "Remote",
                         True, desc))
    return out


def parse_jobicy(payload):
    if not isinstance(payload, dict):
        return []
    out = []
    for j in payload.get("jobs", []) or []:
        desc = (j.get("jobDescription", "") or "") + " " + " ".join(
            (j.get("jobIndustry") or []) + (j.get("jobType") or []))
        out.append(_lead("Jobicy", j.get("url", ""), j.get("companyName", ""),
                         j.get("jobTitle", ""), j.get("jobGeo", "") or "Remote",
                         True, desc))
    return out


def parse_himalayas(payload):
    if not isinstance(payload, dict):
        return []
    out = []
    for j in payload.get("jobs", []) or []:
        url = j.get("applicationLink") or j.get("guid") or ""
        if not str(url).startswith("http"):
            continue
        locs = j.get("locationRestrictions") or []
        location = ", ".join(locs) if locs else "Remote"
        desc = (j.get("description", "") or "") + " " + " ".join(
            (j.get("categories") or []) + (j.get("seniority") or []))
        out.append(_lead("Himalayas", url, j.get("companyName", ""),
                         j.get("title", ""), location, True, desc))
    return out


def parse_greenhouse(payload, slug="", company=""):
    if not isinstance(payload, dict):
        return []
    out = []
    for j in payload.get("jobs", []) or []:
        loc = (j.get("location") or {}).get("name", "") if isinstance(j.get("location"), dict) else ""
        # List endpoint has no description without ?content=true (huge); keep
        # description empty rather than inventing one. Title/location classify.
        out.append(_lead("Greenhouse", j.get("absolute_url", ""),
                         j.get("company_name") or company, j.get("title", ""),
                         loc, "remote" in loc.lower(), ""))
    return out


def parse_lever(payload, slug="", company=""):
    if not isinstance(payload, list):
        return []
    out = []
    for j in payload:
        if not isinstance(j, dict):
            continue
        cats = j.get("categories") or {}
        loc = cats.get("location", "") or ", ".join(cats.get("allLocations") or [])
        desc = j.get("descriptionPlain") or j.get("description") or ""
        desc += " " + " ".join(str(cats.get(k, "")) for k in ("team", "department", "commitment"))
        out.append(_lead("Lever", j.get("hostedUrl", ""), company, j.get("text", ""),
                         loc, (j.get("workplaceType") == "remote" or "remote" in loc.lower()),
                         desc))
    return out


def parse_ashby(payload, slug="", company=""):
    if not isinstance(payload, dict):
        return []
    out = []
    for j in payload.get("jobs", []) or []:
        loc = j.get("location", "") or ""
        secondary = ", ".join(
            (s.get("location", "") if isinstance(s, dict) else str(s))
            for s in (j.get("secondaryLocations") or []))
        if secondary:
            loc = f"{loc}; {secondary}" if loc else secondary
        desc = j.get("descriptionPlain") or j.get("descriptionHtml") or ""
        desc += f" {j.get('department','')} {j.get('team','')} {j.get('employmentType','')}"
        out.append(_lead("Ashby", j.get("jobUrl") or j.get("applyUrl", ""), company,
                         j.get("title", ""), loc,
                         bool(j.get("isRemote")) or j.get("workplaceType") == "Remote",
                         desc))
    return out


def build_fetch_plan(keyword, source, category):
    """(task_label, base_source, url, parser) tasks for legitimate sources."""
    wanted = FETCH_SOURCES if source == "all" else tuple(
        s.strip() for s in source.split(",") if s.strip() in FETCH_SOURCES)
    plan = []
    if "remotive" in wanted:
        queries = [CATEGORIES[c]["query"] for c in CATEGORIES] if category == "all" \
            else [keyword or CATEGORIES[category]["query"]]
        for q in queries:
            qs = urllib.parse.urlencode({"search": q, "limit": 50})
            plan.append((f"Remotive:{q}", "Remotive",
                         f"https://remotive.com/api/remote-jobs?{qs}", parse_remotive))
    if "arbeitnow" in wanted:
        plan.append(("Arbeitnow", "Arbeitnow",
                     "https://www.arbeitnow.com/api/job-board-api", parse_arbeitnow))
    if "remoteok" in wanted:
        plan.append(("RemoteOK", "RemoteOK", "https://remoteok.com/api", parse_remoteok))
    if "jobicy" in wanted:
        plan.append(("Jobicy", "Jobicy",
                     "https://jobicy.com/api/v2/remote-jobs?count=100", parse_jobicy))
    if "himalayas" in wanted:
        plan.append(("Himalayas", "Himalayas",
                     "https://himalayas.app/jobs/api?limit=100", parse_himalayas))
    if "greenhouse" in wanted:
        for slug, name in GREENHOUSE_BOARDS:
            plan.append((f"Greenhouse:{slug}", "Greenhouse",
                         f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs",
                         lambda d, s=slug, n=name: parse_greenhouse(d, s, n)))
    if "lever" in wanted:
        for slug, name in LEVER_BOARDS:
            plan.append((f"Lever:{slug}", "Lever",
                         f"https://api.lever.co/v0/postings/{slug}?mode=json",
                         lambda d, s=slug, n=name: parse_lever(d, s, n)))
    if "ashby" in wanted:
        for slug, name in ASHBY_BOARDS:
            plan.append((f"Ashby:{slug}", "Ashby",
                         f"https://api.ashbyhq.com/posting-api/job-board/{slug}",
                         lambda d, s=slug, n=name: parse_ashby(d, s, n)))
    return plan


def import_csv_text(text):
    rows = list(csv.DictReader(io.StringIO(text)))
    added = duplicates = 0
    for r in rows:
        if not (r.get("title") or "").strip():
            continue
        ok, _ = upsert_lead({"source": (r.get("source") or "Manual-CSV"),
                             "source_url": r.get("source_url") or r.get("url", ""),
                             "company": r.get("company", ""), "website": r.get("website", ""),
                             "title": r.get("title", ""), "location": r.get("location", ""),
                             "remote": (r.get("remote", "") in ("1", "true", "True", "yes")),
                             "recruiter_name": r.get("recruiter_name", ""),
                             "recruiter_email": r.get("recruiter_email") or r.get("email", ""),
                             "description": r.get("description", ""),
                             "category": r.get("category", "")})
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
    headers = build_followup_headers(email) if kind != "initial" else {}
    if mode == "live":
        send_via_smtp(email, subject=headers.get("Subject", ""),
                      headers=headers)  # raises unless env opt-in
    init_db()
    import uuid
    message_id = f"<{uuid.uuid4().hex}@postlens.local>"
    with db() as conn:
        lead = conn.execute("SELECT company,title FROM leads WHERE id=?", (lead_id,)).fetchone()
        subject = headers.get("Subject") or (
            f"Application for {lead['title']}" if lead else "Application")
        conn.execute(
            "INSERT INTO outreach_log (email_key, lead_id, company, title, action,"
            " created_at, kind, mode, message_id, in_reply_to, subject)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (norm_email(email), lead_id, lead["company"] if lead else "",
             lead["title"] if lead else "", "Sent", now_iso(), kind, mode,
             message_id, headers.get("In-Reply-To", ""), subject))
    return "Recorded (simulate)" if mode == "simulate" else "Sent"


def send_via_smtp(to_addr, subject="", body="", headers=None, message_id=""):
    """Live send ONLY with POSTLENS_SMTP_LIVE=1 + SMTP env vars. Default: refuse."""
    if os.environ.get("POSTLENS_SMTP_LIVE") != "1":
        raise RuntimeError("Live SMTP disabled; set POSTLENS_SMTP_LIVE=1 to enable")
    import smtplib
    from email.message import EmailMessage
    msg = EmailMessage()
    msg["From"] = os.environ["POSTLENS_SMTP_USER"]
    msg["To"], msg["Subject"] = to_addr, subject
    for k, v in (headers or {}).items():
        if k in ("In-Reply-To", "References") and v:
            msg[k] = v
    if message_id:
        msg["Message-ID"] = message_id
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
    threading = {}
    if code == 201:
        with db() as conn:
            row = conn.execute(
                "SELECT message_id, in_reply_to, subject FROM outreach_log "
                "WHERE email_key=? ORDER BY id DESC LIMIT 1", (email,)).fetchone()
        if row:
            threading = {"message_id": row["message_id"],
                         "in_reply_to": row["in_reply_to"],
                         "references": row["in_reply_to"],
                         "subject": row["subject"]}
    return jsonify({"ok": code == 201, "result": result, "mode": mode,
                    **threading}), code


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



# ---------------------------------------------------------------------------
# C2C spec (compliant parts): strict filters, JD hook, threading, IMAP sync
# LinkedIn scraping/login automation from the spec is intentionally NOT
# implemented; manual search links + paste/CSV import remain the path.
# ---------------------------------------------------------------------------
BENCH_PHRASES = ("on my bench", "bench candidate", "candidate available",
                 "available consultants", "available consultant",
                 "marketing my consultant", "hotlist", "hot list",
                 "bench sales", "c2c bench", "consultant available",
                 "available on bench", "my consultant is available")
NON_USA_INDICATORS = ("pune", "noida", "hyderabad", "bangalore", "bengaluru",
                      "mumbai", "delhi", "chennai", "india", "canada", "toronto",
                      "london", "united kingdom", "germany", "berlin", "france",
                      "paris", "australia", "singapore", "japan", "tokyo",
                      "netherlands", "amsterdam", "ireland", "dublin", "spain",
                      "poland", "warsaw", "brazil", "mexico", "israel")
DOMAIN_MISMATCH_TITLES = ("qa engineer", "quality assurance", "salesforce",
                          "sap consultant", "sap developer", "mainframe",
                          "cobol", "servicenow", "workday", "peoplesoft",
                          "oracle ebs", "embedded engineer", "firmware engineer",
                          "network engineer", "security analyst", "soc analyst")
JD_KEYWORDS = (
    "Python", "Java", "JavaScript", "TypeScript", "React", "Angular", "Vue",
    "Node.js", "Flask", "Django", "FastAPI", "Spring Boot", "SQL", "PostgreSQL",
    "MySQL", "MongoDB", "Redis", "AWS", "Azure", "GCP", "Docker", "Kubernetes",
    "Terraform", "CI/CD", "Git", "REST APIs", "GraphQL", "Machine Learning",
    "Deep Learning", "NLP", "Computer Vision", "LLM", "Generative AI", "GenAI",
    "PyTorch", "TensorFlow", "scikit-learn", "Pandas", "NumPy", "Spark",
    "Hadoop", "Kafka", "Airflow", "dbt", "Snowflake", "Tableau", "Power BI",
    "Data Analysis", "Statistics", "A/B Testing", "ETL", "Microservices",
    "System Design", "Linux", "Agile", "RAG", "LangChain", "Vector Database",
    "Prompt Engineering", "BERT", "Transformers", "OpenAI", "Vertex AI",
    "MLOps", "Feature Engineering", "Data Pipelines",
)


def is_usa_job(text):
    """Spec is_usa_job: US city/state/explicit terms, non-USA indicators veto."""
    low = (text or "").lower()
    if any(ind in low for ind in NON_USA_INDICATORS):
        # Explicit US terms alongside (multi-location) still count as US.
        if not any(h in low for h in ("united states", "usa", "remote - us", "us only")):
            return False
    if any(h in low for h in _US_HINTS):
        return True
    return bool(_US_STATE_RE.search(text or ""))


def strict_filter_reason(lead):
    """Bench/hotlist + domain-mismatch exclusion for fetched leads."""
    hay = f"{lead.get('title','')} {lead.get('description','')}".lower()
    for phrase in BENCH_PHRASES:
        if phrase in hay:
            return f"bench/hotlist phrase: {phrase}"
    title = (lead.get("title") or "").lower()
    for domain in DOMAIN_MISMATCH_TITLES:
        if domain in title:
            return f"domain mismatch: {domain}"
    return None


def extract_jd_keywords(text, top=3):
    """Top tech keywords from a JD (frequency, JD_KEYWORDS order tiebreak)."""
    low = (text or "").lower()
    scored = []
    for i, kw in enumerate(JD_KEYWORDS):
        n = len(re.findall(r"\b" + re.escape(kw.lower()) + r"\b", low))
        if n:
            scored.append((-n, i, kw))
    scored.sort()
    return [kw for _, _, kw in scored[:top]]


def jd_hook_sentence(text, profile=None):
    kws = extract_jd_keywords(text, 3)
    if not kws:
        return ""
    joined = ", ".join(kws[:-1]) + (" and " if len(kws) > 1 else "") + kws[-1]
    return (f"My hands-on experience with {joined} maps directly to what "
            f"you are looking for in this role.")


def build_followup_headers(email):
    """Threading headers for a follow-up to the original outreach (spec 5.4)."""
    init_db()
    with db() as conn:
        row = conn.execute(
            "SELECT message_id, subject FROM outreach_log WHERE email_key=? "
            "AND (kind='initial' OR kind='' OR kind IS NULL) AND message_id!='' "
            "ORDER BY id DESC LIMIT 1", (norm_email(email),)).fetchone()
    if not row:
        return {}
    subject = row["subject"] or ""
    return {"In-Reply-To": row["message_id"], "References": row["message_id"],
            "Subject": subject if subject.lower().startswith("re:") else f"Re: {subject}"}


def match_replies(sender_emails):
    """Mark leads Replied when a sender matches contacted recruiters."""
    init_db()
    matched = 0
    with db() as conn:
        for sender in sender_emails or []:
            key = norm_email(sender)
            if not key:
                continue
            rows = conn.execute(
                "SELECT id, company, title, status FROM leads WHERE email_key=?",
                (key,)).fetchall()
            for r in rows:
                if r["status"] == "Replied":
                    continue
                conn.execute("UPDATE leads SET status='Replied' WHERE id=?", (r["id"],))
                conn.execute(
                    "INSERT INTO outreach_log (email_key, lead_id, company, title,"
                    " action, created_at, kind, mode) VALUES (?,?,?,?,?,?,?,?)",
                    (key, r["id"], r["company"], r["title"], "Replied",
                     now_iso(), "reply", "imap"))
                matched += 1
    return matched


def check_replies(imap_client=None, since=None):
    """IMAP reply sync (spec 5.5), env-gated; never runs live by default.

    Requires POSTLENS_IMAP_LIVE=1 + POSTLENS_IMAP_HOST/USER/PASSWORD.
    Tests pass a fake imap_client. Read-only INBOX scan, headers only.
    """
    if imap_client is None:
        if os.environ.get("POSTLENS_IMAP_LIVE") != "1":
            return {"enabled": False, "matched": 0,
                    "note": "IMAP sync disabled; set POSTLENS_IMAP_LIVE=1 + "
                            "POSTLENS_IMAP_HOST/USER/PASSWORD to enable"}
        import imaplib
        imap_client = imaplib.IMAP4_SSL(
            os.environ.get("POSTLENS_IMAP_HOST", "imap.gmail.com"),
            int(os.environ.get("POSTLENS_IMAP_PORT", "993")))
        imap_client.login(os.environ["POSTLENS_IMAP_USER"],
                          os.environ["POSTLENS_IMAP_PASSWORD"])
        own_client = True
    else:
        own_client = False
    import email as email_lib
    from email.utils import parseaddr
    try:
        imap_client.select("INBOX", readonly=True)
        criteria = f'(SINCE "{since}")' if since else "ALL"
        status, data = imap_client.search(None, criteria)
        senders = []
        ids = (data[0].split() if data and data[0] else [])
        for mid in ids[-500:]:
            status, msg_data = imap_client.fetch(mid, "(BODY.PEEK[HEADER.FIELDS (FROM)])")
            for part in msg_data or []:
                if isinstance(part, tuple) and part[1]:
                    msg = email_lib.message_from_bytes(part[1])
                    addr = parseaddr(msg.get("From", ""))[1]
                    if addr:
                        senders.append(addr)
        return {"enabled": True, "scanned": len(ids),
                "matched": match_replies(senders)}
    finally:
        if own_client:
            try:
                imap_client.logout()
            except Exception:
                pass


@pro_bp.route("/api/imap/sync", methods=["POST"])
def api_imap_sync():
    result = check_replies()
    return jsonify(result), (200 if result["enabled"] else 403)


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
  .chips { display:flex; gap:6px; flex-wrap:wrap; margin-top:8px; }
  .chip { background:#1e293b; border:1px solid var(--border); color:var(--text);
          border-radius:99px; padding:4px 10px; font-size:12px; cursor:pointer; }
  .chip.active { border-color:var(--accent); color:var(--accent); }
  .stats { font-size:12px; color:var(--muted); line-height:1.7; }
  .stats b { color:var(--text); }
</style>
</head>
<body>
<header>
  <div class="brand">Post<span>Lens</span> Pro <span class="muted">Live Leads · Tailored CV · Duplicate Guard</span></div>
  <div class="controls">
    <select id="cat" title="Category">
      <option value="all">All categories</option>
      <option value="ai-ml-intern">AI/ML Intern</option>
      <option value="genai-intern">GenAI Intern</option>
      <option value="data-science-intern">Data Science Intern</option>
      <option value="swe-intern">SWE Intern</option>
      <option value="ai-ml-engineer">AI/ML Engineer</option>
      <option value="data-scientist">Data Scientist</option>
      <option value="software-engineer">Software Engineer</option>
      <option value="remote-us">Remote-US</option>
      <option value="india">India</option>
    </select>
    <select id="src" title="Source">
      <option value="all">All free sources</option>
      <option value="remotive">Remotive</option><option value="arbeitnow">Arbeitnow</option>
      <option value="remoteok">RemoteOK</option><option value="jobicy">Jobicy</option>
      <option value="himalayas">Himalayas</option><option value="greenhouse">Greenhouse boards</option>
      <option value="lever">Lever boards</option><option value="ashby">Ashby boards</option>
    </select>
    <input id="kw" placeholder="Optional keyword" style="width:140px">
    <button onclick="fetchLive()">Fetch Live Leads</button>
    <a class="btn btn-sec" href="/pro/api/export.csv">Export CSV</a>
  </div>
</header>
<div id="toast" class="toast"></div>
<main>
  <div class="panel">
    <input id="search" placeholder="Filter company, role, email, status..." style="width:100%" oninput="renderList()">
    <div class="chips" id="regionChips">
      <button class="chip active" data-region="all" onclick="setRegion('all',this)">All regions</button>
      <button class="chip" data-region="india" onclick="setRegion('india',this)">India</button>
      <button class="chip" data-region="remote" onclick="setRegion('remote',this)">Remote</button>
      <button class="chip" data-region="us" onclick="setRegion('us',this)">US</button>
      <button class="chip" data-region="worldwide" onclick="setRegion('worldwide',this)">Worldwide</button>
    </div>
    <div class="grid2" style="margin-top:8px">
      <select id="f_cat" onchange="renderList()"><option value="all">All categories</option></select>
      <select id="f_src" onchange="renderList()"><option value="all">All sources</option></select>
    </div>
    <div id="stats" class="stats" style="margin-top:10px">Loading counts…</div>
    <details>
      <summary class="muted" style="cursor:pointer">Career sites (manual): LinkedIn · Naukri · Indeed · Unstop</summary>
      <p class="muted">These sites are not scraped. Open a prefilled search, then paste the posting below or CSV-import it.</p>
      <div id="manualLinks" class="stats">Loading search links…</div>
      <label>Paste-a-posting quick-add</label>
      <div class="grid2">
        <select id="p_site"><option>LinkedIn</option><option>Naukri</option><option>Indeed</option><option>Unstop</option></select>
        <input id="p_loc" placeholder="Location (e.g. Hyderabad / Remote - US)">
        <input id="p_co" placeholder="Company *">
        <input id="p_title" placeholder="Role Title *">
      </div>
      <input id="p_url" placeholder="Posting URL" style="width:100%;margin-top:8px">
      <textarea id="p_desc" placeholder="Paste posting text — recruiter email/website are extracted automatically" style="min-height:80px;margin-top:8px"></textarea>
      <button style="margin-top:8px;width:100%" onclick="pasteLead()">Add Pasted Lead</button>
      <label>CSV import</label>
      <input type="file" id="csvFile" accept=".csv" style="width:100%">
      <button class="btn-sec" style="margin-top:8px;width:100%" onclick="importCsv()">Import CSV</button>
    </details>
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
    <p class="muted">Click <strong>Fetch Live Leads</strong> (All categories) to pull real openings from Remotive, Arbeitnow, RemoteOK, Jobicy, Himalayas and Greenhouse/Lever/Ashby company boards — including US/international roles. LinkedIn/Naukri/Indeed/Unstop are manual-only: use the search links + paste-a-posting on the left.</p>
  </div>
</main>
<script>
let leads = [], activeId = null, regionFilter = 'all';
const CATS = {'ai-ml-intern':'AI/ML Intern','genai-intern':'GenAI Intern','data-science-intern':'Data Science Intern','swe-intern':'SWE Intern','ai-ml-engineer':'AI/ML Engineer','data-scientist':'Data Scientist','software-engineer':'Software Engineer','remote-us':'Remote-US','india':'India'};
function esc(x){return String(x??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));}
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
async function loadStats(){
  const st = await (await fetch('/pro/api/stats')).json();
  const cats = Object.entries(st.by_category).map(([k,v])=>`<b>${esc(v.label)}</b> ${v.count}`).join(' · ');
  const srcs = Object.entries(st.by_source).map(([k,v])=>`<b>${esc(k)}</b> ${v}`).join(' · ') || 'none yet';
  const regs = Object.entries(st.by_region).map(([k,v])=>`<b>${esc(k)}</b> ${v}`).join(' · ');
  document.getElementById('stats').innerHTML =
    `<b>${st.total} leads</b> · Outreach sent ${st.outreach?.sent||0} · replied ${st.outreach?.replied||0} · follow-ups ${st.outreach?.followups||0}<br>Categories: ${cats}<br>Sources: ${srcs}<br>Regions: ${regs}`;
  const fc = document.getElementById('f_cat'), cur = fc.value;
  fc.innerHTML = '<option value="all">All categories</option>' +
    Object.entries(CATS).map(([k,v])=>`<option value="${k}">${v}</option>`).join('');
  fc.value = cur || 'all';
  const fs = document.getElementById('f_src'), curs = fs.value;
  fs.innerHTML = '<option value="all">All sources</option>' +
    Object.keys(st.by_source).sort().map(k=>`<option>${esc(k)}</option>`).join('');
  fs.value = curs || 'all';
}
async function loadManualLinks(){
  const d = await (await fetch('/pro/api/search-links?category=all')).json();
  document.getElementById('manualLinks').innerHTML = Object.values(d.categories).map(c =>
    `<div><b>${esc(c.label)}</b>: ` + Object.entries(c.links).map(([site,url]) =>
      `<a href="${esc(url)}" target="_blank" rel="noopener">${esc(site)} ↗</a>`).join(' · ') + '</div>'
  ).join('');
}
function setRegion(r, el){
  regionFilter = r;
  document.querySelectorAll('#regionChips .chip').forEach(c=>c.classList.toggle('active', c===el));
  renderList();
}
async function loadLeads(){
  const res = await fetch('/pro/api/leads');
  leads = await res.json();
  loadStats();
  renderList();
  if(!activeId && leads.length) selectLead(leads[0].id);
  else if(activeId){ const f = leads.find(x=>x.id===activeId); if(f) renderDetail(f); }
}
function renderList(){
  const q = document.getElementById('search').value.toLowerCase();
  const box = document.getElementById('list');
  const fc = document.getElementById('f_cat').value, fs = document.getElementById('f_src').value;
  const filtered = leads.filter(l =>
    (!q || (l.company+' '+l.title+' '+l.recruiter_email+' '+l.status+' '+(l.category||'')).toLowerCase().includes(q)) &&
    (fc==='all' || (l.categories||'').split(',').includes(fc)) &&
    (fs==='all' || l.source===fs) &&
    (regionFilter==='all' || (l.regions||[]).includes(regionFilter)));
  box.innerHTML = filtered.length ? filtered.map(l => `
    <div class="item ${l.id===activeId?'active':''}" onclick="selectLead(${l.id})">
      <div style="display:flex;justify-content:space-between;gap:6px">
        <strong>${esc(l.title)}</strong>
        <span class="badge ${badgeClass(l.status)}">${l.status}</span>
      </div>
      <div class="muted">${esc(l.company)} · ${esc(l.location||'Remote')} · ${esc(l.source)}</div>
      <div class="muted">${(l.categories||'').split(',').filter(Boolean).map(c=>CATS[c]||c).join(' · ')}${l.country?' · '+esc(l.country):''}${l.remote_scope?' · '+esc(l.remote_scope):''}</div>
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
        <div class="muted">${esc(l.company)} · ${esc(l.location||'Remote')} · Source: <a href="${esc(l.source_url)}" target="_blank" rel="noopener">${esc(l.source)} ↗</a></div>
        <div class="muted">Category: ${esc(CATS[l.category]||l.category||'—')} · All: ${esc((l.categories||'').split(',').map(c=>CATS[c]||c).join(', '))} · Country: ${esc(l.country||'—')} · Scope: ${esc(l.remote_scope||'—')} · Fetched: ${esc(l.created_at||'')}</div>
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
  const cat = document.getElementById('cat').value;
  toast(cat==='all' ? 'Fetching every category from all free sources (boards take a while)…'
                    : 'Fetching live jobs…');
  const res = await fetch('/pro/api/fetch', {
    method:'POST', headers:{'Content-Type':'application/json'},
    body: JSON.stringify({keyword: document.getElementById('kw').value,
                          source: document.getElementById('src').value, category: cat})
  });
  const d = await res.json();
  if(!res.ok){ toast(d.error || 'Fetch failed', true); return; }
  const byCat = Object.entries(d.db_by_category||{}).map(([k,v])=>`${CATS[k]||k}: ${v}`).join(', ');
  toast(`Added ${d.added} new leads (${d.skipped_duplicates} duplicates, ${d.skipped_irrelevant} irrelevant skipped). DB by category — ${byCat}` +
        (d.errors.length?' Errors: '+d.errors.join('; '):''), d.errors.length>0);
  loadLeads();
}
async function pasteLead(){
  const res = await fetch('/pro/api/leads/paste', {
    method:'POST', headers:{'Content-Type':'application/json'},
    body: JSON.stringify({site: p_site.value, company: p_co.value, title: p_title.value,
      source_url: p_url.value, location: p_loc.value, description: p_desc.value})
  });
  const d = await res.json();
  toast(res.ok ? `Added as ${d.source} (manual).` : (d.error || 'Duplicate URL already exists.'), !res.ok);
  if(res.ok) loadLeads();
}
async function importCsv(){
  const f = document.getElementById('csvFile').files[0];
  if(!f){ toast('Choose a CSV file first.', true); return; }
  const fd = new FormData(); fd.append('file', f);
  const res = await fetch('/pro/api/import', {method:'POST', body: fd});
  const d = await res.json();
  toast(res.ok ? `CSV: added ${d.added}, duplicates ${d.duplicates} of ${d.found}.` : (d.error||'Import failed'), !res.ok);
  if(res.ok) loadLeads();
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
loadLeads(); loadManualLinks();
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
