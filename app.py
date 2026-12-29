"""Run this file to open the local Flask demo."""

import json
from pathlib import Path

import pandas as pd
from flask import Flask, Response, render_template, request, url_for

from email_templates import make_draft
from extractor import EMAIL, extract_info
from filters import COUNTRIES, KEYWORDS, country_of, filter_posts

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 2_000_000  # CSV import headroom
DATA_FILE = Path(__file__).parent / "data" / "sample_posts.json"
from postlens_pro import pro_bp  # PostLens Pro: live leads at /pro/
app.register_blueprint(pro_bp)
# The sample was written at this instant. Move all dates together when starting the app.
SAMPLE_TIME = pd.Timestamp("2026-12-18T05:24:00Z")
DEMO_TIME = pd.Timestamp.now(tz="UTC").floor("s")
DEFAULT_NAME = "Alex Morgan"
DEFAULT_SKILLS = "Java, Python and SQL"
CSV_FIELDS = ["id", "author_name", "email", "phone", "job_title", "company",
              "location", "posted_at", "matched_keywords", "post_text"]


def load_posts(path: Path) -> pd.DataFrame:
    """Check the local file before using it, then update dates in memory only."""
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, list) or not data:
        raise ValueError("Expected a nonempty list of posts.")
    seen = set()
    for post in data:
        if not isinstance(post, dict) or type(post.get("id")) is not int or post["id"] in seen:
            raise ValueError("Each post needs a unique numeric ID.")
        seen.add(post["id"])
        for field in ("author_name", "post_text", "posted_at", "location"):
            if not isinstance(post.get(field), str) or not post[field].strip():
                raise ValueError(f"Missing or invalid {field}.")
        emails = EMAIL.findall(post["post_text"])
        if not emails or any(not address.lower().endswith("@example.com") for address in emails):
            raise ValueError("Use only fictional example.com email addresses.")
        if country_of(post["location"]) not in [c.upper() for c in COUNTRIES if c != "All"]:
            raise ValueError("Unknown sample country.")
        stamp = pd.Timestamp(post["posted_at"])
        if pd.isna(stamp) or stamp.tzinfo is None:
            raise ValueError("Each timestamp needs a time zone.")
        post.setdefault("availability", False)
        post.setdefault("question", "")
        if not isinstance(post["question"], str) or not isinstance(post["availability"], bool):
            raise ValueError("Check the optional question and availability fields.")
    posts = pd.DataFrame(data)
    dates = pd.to_datetime(posts["posted_at"], utc=True, format="ISO8601")
    posts["posted_at"] = DEMO_TIME - (SAMPLE_TIME - dates)
    return posts


def read_options(form) -> dict:
    """Read the filter controls. Only the first visit uses all keywords by default."""
    raw_hours = form.get("hours", "24")
    if not raw_hours.isascii() or not raw_hours.isdigit() or len(raw_hours) > 3:
        raise ValueError("Enter a whole number of hours from 1 to 168.")
    selected = form.getlist("keyword") if form else list(KEYWORDS)
    if len(selected) != len(set(selected)) or form.get("c2c", "0") not in {"0", "1"}:
        raise ValueError("Please reset the filters and try again.")
    return dict(keywords=selected, hours=int(raw_hours), country=form.get("country", "US"),
                c2c_only=form.get("c2c") == "1")


def profile_field(key: str, default: str, limit: int) -> str:
    """Keep each draft detail short, nonempty and on one line."""
    value = request.form.get(key, default).strip()
    if not value or len(value) > limit or not value.isprintable():
        raise ValueError(f"Enter {key.replace('_', ' ')} on one line, up to {limit} characters.")
    return value


def filtered_records(posts, options) -> list[dict]:
    """Extract fields only for rows that passed the filters."""
    results = filter_posts(posts, now=DEMO_TIME, **options).to_dict("records")
    for row in results:
        row.update(extract_info(row["post_text"]))
        minutes = int((DEMO_TIME - row["posted_at"]).total_seconds() // 60)
        row["age"] = f"{minutes}m" if minutes < 60 else f"{minutes // 60}h"
        row["posted_at"] = row["posted_at"].isoformat()
    return results


def export_csv(rows: list[dict]) -> Response:
    """Create the same table as a download, leaving out the private draft details."""
    table = pd.DataFrame(rows, columns=CSV_FIELDS)
    table["matched_keywords"] = table["matched_keywords"].str.join(", ")
    # Prevent a spreadsheet from evaluating text as a formula.
    for column in CSV_FIELDS:
        if column != "id":
            unsafe = table[column].str.lstrip().str.startswith(("=", "+", "-", "@"))
            table.loc[unsafe, column] = "'" + table.loc[unsafe, column]
    return Response(table.to_csv(index=False), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=recruiter-posts.csv"})


@app.get("/api/posts")
@app.get("/api/posts/<int:post_id>")
def api_posts(post_id=None):
    """Return local contacts as JSON. A numeric ID looks up one sample directly."""
    try:
        posts = load_posts(DATA_FILE)
    except (OSError, ValueError, OverflowError):
        return {"error": "Check the sample JSON file."}, 500

    if post_id is not None:
        source = posts.loc[posts["id"] == post_id]
        if source.empty:
            return {"error": "No sample post with that ID."}, 404
        post = source.iloc[0]
        return {"id": post_id, "author_name": post["author_name"],
                "location": post["location"], **extract_info(post["post_text"])}

    # Use the same defaults as the inbox when a filter is omitted.
    params = request.args.copy()
    if set(params) - {"keyword", "hours", "country", "c2c", "q"}:
        return {"error": "Use keyword, hours, country, c2c or q."}, 400
    if "keyword" not in params:
        params.setlist("keyword", list(KEYWORDS))
    try:
        rows = filtered_records(posts, read_options(params))
    except ValueError as error:
        return {"error": str(error)}, 400
    query = params.get("q", "").strip().casefold()
    items = []
    for row in rows:
        text = " ".join([row["post_text"], row["location"], row["author_name"]])
        if query in text.casefold():
            items.append({key: row[key] for key in CSV_FIELDS})
    return {"source": "fictional samples", "count": len(items), "posts": items}


@app.route("/", methods=["GET", "POST"])
@app.get("/export.csv", endpoint="csv_download")
def index():
    """Use the same validated filters for the page and for its CSV link."""
    try:
        posts = load_posts(DATA_FILE)
    except (OSError, ValueError, OverflowError):
        app.logger.exception("Sample file could not be read")
        return render_template("error.html", message="Check data/sample_posts.json and try again."), 500

    try:
        form = request.form if request.method == "POST" else request.args
        options = read_options(form)
        rows = filtered_records(posts, options)
        if request.path == "/export.csv":
            return export_csv(rows)
        name = profile_field("your_name", DEFAULT_NAME, 60)
        skills = profile_field("your_skills", DEFAULT_SKILLS, 160)
    except ValueError as error:
        return render_template("error.html", message=str(error)), 400

    # Prepare every eligible post once so the browser can filter without reloading.
    all_rows = filtered_records(posts, {"country": "All", "hours": 168})
    contracts = filter_posts(posts, country="All", hours=168, c2c_only=True, now=DEMO_TIME)
    selected = {row["id"] for row in rows}
    for row in all_rows:
        row["visible"] = row["id"] in selected
        row["contract"] = row["id"] in contracts["id"].values
        row["country"] = country_of(row["location"])
        row["minutes"] = int((DEMO_TIME - pd.Timestamp(row["posted_at"])).total_seconds() // 60)
        row["draft"] = make_draft(row["author_name"], row["job_title"], name, skills,
                                  row["company"], row["question"], row["availability"])
    # The URL contains filters only. Drafts and profile fields stay out of it.
    csv_url = url_for("csv_download", keyword=options["keywords"], hours=options["hours"],
                      country=options["country"], c2c=int(options["c2c_only"]))
    return render_template("index.html", rows=all_rows, count=len(rows), total=len(posts), fields=CSV_FIELDS, options=options,
                           keywords=KEYWORDS, countries=COUNTRIES, name=name, skills=skills,
                           csv_url=csv_url, snapshot=DEMO_TIME.strftime("%d %b %Y · %H:%M UTC"))


@app.get('/outreach')
def outreach_page():
    return Response(Path(__file__).with_name('PostLens-Outreach.html').read_text(encoding='utf8'),mimetype='text/html')

@app.get('/assessment')
def assessment_page():
    return render_template('assessment.html')

@app.route('/api/assessment', methods=['GET','POST'])
def assessment_api():
    from assessment import evaluate
    if request.method=='GET':
        return evaluate(json.loads(DATA_FILE.read_text(encoding='utf8')), SAMPLE_TIME.to_pydatetime())
    try:
        return evaluate(request.get_json())
    except (ValueError,TypeError):
        return {'error':'Expected an array of posts with author_name, location, post_text and ISO posted_at with timezone.'},400

if __name__ == "__main__":
    import os
    app.run(host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", "5050")), debug=False)
