---
title: PostLens Pro
emoji: 🔎
colorFrom: teal
colorTo: indigo
sdk: docker
app_port: 7860
pinned: false
---

# PostLens Pro — live internship outreach & tailored CV

Unified Flask app (free-only). Original demo inbox at `/`, **PostLens Pro at `/pro/`**.

## Run (Windows)
Double-click `Start-PostLens-Pro.cmd` (creates `.venv` with Python 3.12 if available,
installs `requirements.txt`, serves on http://127.0.0.1:5050/pro/).

## Run (manual / Linux / macOS)
    python3.12 -m venv .venv && .venv/bin/pip install -r requirements.txt
    PORT=5050 .venv/bin/python app.py        # then open http://127.0.0.1:5050/pro/
    .venv/bin/python -m pytest -q            # full test suite (mocked HTTP, no network)

## Pro features
- Live fetchers (free, no key, public APIs only): Remotive, Arbeitnow,
  RemoteOK, Jobicy, Himalayas, plus Greenhouse / Lever / Ashby public company
  boards (curated AI/tech boards verified live; e.g. Anthropic, Scale AI,
  Databricks, Stripe on Greenhouse; Palantir, CRED on Lever; OpenAI,
  Perplexity, Cohere, LangChain, Snowflake on Ashby) — strong US/international
  coverage. Relevance-filtered; every lead keeps its real source URL + fetched
  date and is attributed to its source.
- Categories: AI/ML Intern, GenAI Intern, Data Science Intern, SWE Intern,
  AI/ML Engineer, Data Scientist, Software Engineer, Remote-US, India.
  `POST /pro/api/fetch {"category":"all","source":"all"}` fetches every
  category across all sources (top records per category, deduped); a single
  category slug/label also works. Leads store category/categories, country and
  remote scope; UI filters by category, source and region chips
  (India / Remote / US / Worldwide) and shows per-category/source counts
  (`GET /pro/api/stats`, `GET /pro/api/categories`).
- Career sites LinkedIn / Naukri / Indeed / Unstop are **manual-only** (never
  scraped, per their terms): the dashboard provides prefilled search links per
  category (`GET /pro/api/search-links`), a paste-a-posting quick-add
  (`POST /pro/api/leads/paste`, labelled `Manual-LinkedIn` etc., extractor
  pulls recruiter email/website), the manual lead form, and CSV import.
- SQLite (`data/postlens_pro.db`, override with `POSTLENS_DB`): dedupe on normalized
  URL (`source_key` UNIQUE) and recruiter email (`email_key` flag + ledger block).
- Recruiter email/website extraction from descriptions with junk filtering
  (example.com, image/CDN filenames). Edit recruiter name/email/website/status in UI.
- Manual lead form + CSV import (`POST /pro/api/import`, columns:
  title,company,source_url,recruiter_name,recruiter_email,website,location,remote,description).
- Personalized draft from `profile.json` (edit placeholders: email/phone/LinkedIn),
  Edit / Regenerate / Copy / mailto. Outreach ledger blocks duplicate initial sends
  and Do-Not-Contact; follow-ups gated at Day 7 / Day 14.
  `POST /pro/api/leads/<id>/outreach {"kind":"initial|followup7|followup14","mode":"simulate"}`
  Simulate is the default. Live SMTP only if `POSTLENS_SMTP_LIVE=1` plus
  `POSTLENS_SMTP_HOST/USER/PASSWORD` env vars — never hardcode credentials.
- Tailored 1-page ATS CV PDF per lead (`/pro/api/cv/<id>.pdf`, reportlab,
  skills/projects ranked against the job description, deterministic, no LLM).
- REST API: `GET/POST /pro/api/leads`, `PATCH/DELETE /pro/api/leads/<id>`,
  `POST /pro/api/fetch`, `GET /pro/api/stats`, `GET /pro/api/search-links`,
  `POST /pro/api/leads/paste`, `GET /pro/api/export.csv`, `POST /pro/api/do-not-contact`.

Never invent recruiter emails or job openings: leads come from the live APIs
(with source URL) or your own manual/CSV entry.

---

# PostLens | Recruitment outreach review

Open **PostLens-Outreach.html** directly in a browser. Switch between four snapshots of the same simulated campaign, select a recruiter to see the decision, and export a filtered CSV. The dashboard cannot send mail. Run `python demo.py` to regenerate the snapshots from the Python delivery pipeline. These five fictional contacts are a separate repeat-send test after the 30-post hiring demo.

## Windows quick start

From the extracted PostLens folder with Python 3.10+ and dependencies installed, run the commands below. Each review is written to out/<mode>/<sender>/review.html. The single-role sample uses simulation-java. The original Start-PostLens.cmd opens the filtering app.

    python -m pip install -r requirements.txt
    python -m pytest -q
    python demo.py
    python main.py --java --simulate
    python main.py --java --simulate
    python main.py --java --simulate --follow --days 7 --advance 7

## Approval and delivery

Use verified candidate data and an approved template in a private profile JSON. Add a list such as `"suppress": ["no-contact@example.com", "@blocked.example"]` to block addresses or whole domains. Do not send sample candidate data to real contacts. Provide authorized posts in the schema below. Preview and simulation have separate histories from live outreach.

    python main.py --java --input posts.json --profile profiles/client.json
    python main.py --java --input posts.json --profile profiles/client.json --live --batch --limit 5

The second command requires Gmail app credentials in the environment. It prepares the actual live queue and pauses. Inspect out/live/<sender>/review.html and each PDF before approving the exact count shown. Anything else cancels delivery. Omit --batch for individual approval. Run the same command with --follow --days 7 on a later date to process eligible reminders. This is an operator-triggered run. It does not install a scheduler. The default interval remains three days unless --days is specified. IMAP checks the sender and thread headers for replies before sending a reminder. A reply received after the check can still cross a send.

## Duplicate controls and recovery

Keep the entire out folder private and persistent. Use the same working directory and sender for all runs. Live Java and multi-role processes share a lock and delivery records. Each sender can send one initial message and one reminder per normalized recruiter mailbox. An initial post can only be used once per sender, even for a different contact. URL comparison uses hostname and path, ignoring query and fragment. This can merge URLs that distinguish jobs by query only. Gmail aliases, different mailboxes for the same person, and different machines are not automatically linked.

delivery.sqlite contains claims and decision events. The CSV keeps thread history and reply flags. Existing CSV contacts remain blocked. An older history without post URLs cannot detect a repost under a new contact. Back up these files together. Never delete the ledger to retry. Check Sent means the process reserved a message and could not confirm completion. Compare the claim's Message-ID with the sender's Sent folder. Keep the reservation until an operator reconciles the mailbox and local history. There is no automatic retry for uncertain deliveries. The daily limit counts completed and uncertain deliveries. review.html and review.json are snapshots of the latest run. One process may run per sender and mode at a time.

# PostLens | Java Developer assessment edition

Open PostLens-Java.html for the offline review. Select Excluded to see why a post failed, then Selected for the recruiter and draft. The bundled original demo covers several roles. The new view narrows the same 30 fictional posts to one qualifying Java Developer contact in Austin.

## Run the focused workflow

From this directory, install the requirements below and run `python app.py`. Visit http://127.0.0.1:5000/assessment. GET /api/assessment uses the fixed sample clock. POST a JSON array to /api/assessment for current-time screening (up to 100 posts and 16 KiB per request). Each record needs author_name, post_text, location ending in US or USA, and posted_at with an ISO time zone. Optional fields include id and url. The endpoint returns one decision per post and the first listed contact per selected post. It never sends mail. Review all addresses manually.

    python main.py --java --simulate
    python main.py --java --simulate --advance 7 --days 7 --follow

Inspect out/simulation-java/alex@example.com for decisions.json, CSVs, the candidate PDF, EML drafts and analytics. For an authorized export use `python main.py --java --input posts.json`. For permitted LinkedIn use install Playwright separately and run `python main.py --java --linkedin`. A first interactive sign-in is required. Later launches reuse the local session. The seven-day option above overrides the original three-day default.

The Java filter treats Bench, Sales, W2, Full-Time and Hotlist as exclusions. It rejects ambiguous locations and uses the first matching contact, so review the original post before outreach. The template is illustrative. Replace it in profile.json with approved wording and use verified candidate facts. The assessment PDF describes a broader system including Word layout preservation and batch delivery. Those features are outside this build. No live account validation is implied.

# PostLens | API C2C assessment

**Mohammad Kashif Hussain** · [Portfolio](https://kashifhussaintech.github.io/)

Open [PostLens-Offline.html](PostLens-Offline.html) to explore the fictional inbox immediately. The Flask API and the command-line pipeline share the same sample posts and filtering logic. The CLI uses its own candidate profile and history. Changes in the web interface stay in the browser.

## Reproduce the assessment

Run these commands from the extracted project directory with Python 3.10 or newer in a fresh virtual environment.

```sh
python -m pip install -r requirements.txt
python -m pytest -q
python main.py --simulate
python main.py --simulate --advance 4 --reply maya.brooks@example.com --follow
```

Open `out/simulation/alex@example.com/analytics_report.html`. The fixed sample clock gives 12 recent US keyword matches, four eligible contracts, one simulated reply and three threaded reminders. Repeating the simulation keeps the same history. Rename the simulation output directory to start over. Each recipient folder contains a readable email file and a PDF with relevant evidence ranked first. The history CSV records message IDs, timestamps and replies.

## Optional integrations

- Run `python main.py` for file-only previews. Supply `--input posts.json` for an authorized JSON export in the sample schema using current ISO timestamps. Include the US country code at the end of the location and the role on the first line.
- Pass `--profile profiles/client.json` for each candidate. Copy profile.json and replace all fictional details and the sample template with verified facts and approved wording. The supplied PDF layout is generated from structured data. It does not preserve an existing Word layout.
- With permission to automate the source, install Playwright and run `python -m playwright install chromium`, then `python main.py --linkedin`. Sign in interactively once. The browser retains the session in .browser. Search uses the US and past-day filters. English labels, location rules, relative timestamps and site selectors can miss or misclassify posts. Review the source links.
- Optional `--ai` sends the job text and evidence to Groq for ranking. Set GROQ_MODEL and GROQ_API_KEY in the environment only with consent. The model can reorder existing statements. The default local ranking shares no data.
- Use a dedicated authorized Gmail profile with GMAIL_APP_PASSWORD in the environment. With external input and a real profile, `--live` checks IMAP for matching sender and thread headers before prompting for each SMTP message. Review the draft and PDF before typing the displayed confirmation. Run again with `--follow --days 3` for a single reminder per unanswered thread. The default limit is ten deliveries per sender per UTC day. Use one process per sender. Check Sent before retrying ambiguous network failures. Keep local browser data, output files and credentials private.

## Verification scope

The automated suite exercises local data, API behavior, filtering, PDFs, message headers, duplicate suppression and simulated replies. Live LinkedIn, external AI and Gmail delivery require separate account testing. The demo uses sample wording because the team email template was unavailable.

## PostLens · Recruiter Post Filter & Email Draft Generator

PostLens is a Flask demo for exploring 30 fictional recruiter posts. It runs on your computer with local JSON, pandas and regular expressions. All contact addresses use `example.com`. No credentials or API keys are needed.

[Watch the narrated demo (55 seconds)](demo/PostLens-Demo.mp4) · [Follow the chapter guide](demo/README.md) · [Download the offline demo](PostLens-Offline.html)

The video walks through the same example you can try below. Find the Java role in Austin, inspect the contact returned by Flask, and edit a reply to Maya. English subtitles and time ranges appear below each scene. The chapter guide explains the code behind each step.

## Quick start

Extract the ZIP first. To run the Flask project on Windows, double-click **Start-PostLens.cmd**. It uses Python 3.10 or newer, installs packages inside a local virtual environment on first use, runs the tests and calls `launch.py` to open your browser on a free local port. Keep the window open. Press Ctrl+C to stop.

For a browser-only demo, open **PostLens-Offline.html**. Python checks all 30 examples when building this file. The 25 posts matching at least one keyword are available for offline filtering. No Python installation is needed.

## Manual start on Windows

Install Python 3.10 or newer. Extract the ZIP, open the **PostLens** folder containing `app.py`, then open PowerShell there. Run each line in order.

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe app.py
```

## Start on macOS or Linux

Open a terminal in the folder containing `app.py` with Python 3.10 or newer installed.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m pytest -q
.venv/bin/python app.py
```

Open [http://127.0.0.1:5000](http://127.0.0.1:5000) in your browser. Keep the terminal open. Press **Ctrl+C** to stop. After setup, just repeat the last command to restart. Installing packages needs internet access. The demo itself works offline.

## Try it

1. Start with **12 US matches** from the last 24 hours. Search for “ticketing” to find Maya’s Java opening. Change the country, time window (1–168 hours) or keywords to update results immediately. Posts need one selected keyword. The search also recognizes W-2 and full time.
2. Clear the search and turn on **C2C openings only**. You’ll see four posts. This optional rule requires C2C and skips bench, hotlist, candidate availability, full-time and W2 mentions.
3. Star a post, then choose **Saved** to review your shortlist. Both tabs follow your current filters. **Reset filters** keeps your stars and edits.
4. Set a name and skills in **Draft profile**. Select **Draft** to compare a reply with its source. Edit the wording and select **Copy draft**. Profile updates leave edited replies alone. Stars and changes last until the page reloads.
5. **Export CSV** downloads the visible list in the selected order. Drafts and profile details stay out of the file. A leading apostrophe protects spreadsheet cells that begin with formula characters.

**Demo clock.** The JSON holds fixed ISO timestamps relative to 18 December 2026 at 05:24 UTC. At startup, Flask shifts them together in memory to preserve their ages. The browser uses those ages at page load for the table and CSV. The time window includes both endpoints and excludes future posts. Countries come from the final comma-separated location field.

## File guide

| File | What it does |
| --- | --- |
| `app.py` | Loads and validates data, handles the Flask page and builds CSV files. |
| `data/sample_posts.json` | Contains all 30 fictional examples. |
| `filters.py` | Matches keywords, checks dates and countries, and applies the optional C2C rule. |
| `extractor.py` | Reads labeled fields or “Hiring a … at …” sentences and finds emails and US-style phone numbers. Missing details stay blank. |
| `email_templates.py` | Builds greetings and replies using the sample questions and profile. |
| `templates/index.html`, `templates/error.html` | Display the results and readable error messages. |
| `static/style.css`, `static/app.js` | Style the page and handle the profile, expandable drafts and clipboard. |
| `tests/test_filters.py`, `tests/test_extractor.py`, `tests/test_app.py` | Test individual rules, sample data, validation, drafts and exports. |
| `build_offline.py` | Run with Python after edits to rebuild the standalone HTML. |
| `requirements.txt` | Lists Flask, pandas, ReportLab and pytest. |

## Web demo scope


The Flask demo has no account access, scraping, email delivery, reply tracking or automated follow-ups. It binds only to the local machine. Keep the sample data fictional.

## API walkthrough

Run Flask and open these paths after the local address printed in the terminal.

- `/api/posts` returns 12 matching US posts from the sample day.
- `/api/posts?hours=24&country=US&c2c=1` returns four likely C2C openings.
- `/api/posts?keyword=Java%20Developer&keyword=W2&q=ticketing` finds the ticketing project.
- `/api/posts/1` returns the contact details extracted from the first fictional post.

Open **Draft** and expand **Recruiter details · JSON** to see the last request in action. The standalone HTML uses its built-in copy. Only the Flask version serves HTTP requests. Both versions work without an external service.

Under **Draft profile**, expand **Use a team template** to paste approved wording. You can include `{recruiter_name}`, `{role}`, `{company}`, `{my_name}` and `{my_skills}`. Leave the field empty for sample wording. Edited drafts stay unchanged until you select **Restore draft**.

Run `python -m pytest -q` in the virtual environment to check the API, filters, extraction and exports. The time window is a rolling number of hours relative to the demo clock. The web app has no account login, live post collection or sending endpoint.

## Hugging Face Space deployment (one step once token arrives)
Repo root is Space-ready: `Dockerfile` (Flask on port 7860, `HOST=0.0.0.0`,
SQLite at `/tmp/postlens_pro.db`) + README frontmatter (`sdk: docker`,
`app_port: 7860`). Create a Docker Space, push this folder, it builds and
serves PostLens Pro at `/pro/` (demo inbox at `/`). No secrets required;
live SMTP stays off unless `POSTLENS_SMTP_LIVE=1` + SMTP env vars are set
as Space secrets. Note: Space storage is ephemeral — leads DB resets on
rebuild/restart unless a persistent volume / external DB is attached.
- C2C spec alignment (compliant parts): strict fetched-lead filters
  (bench/hotlist phrases, domain-mismatch titles, non-USA vs US city/state
  detection via `is_usa_job`), JD keyword hook (top-3 tech keywords) in
  outreach drafts, analytics in `/pro/api/stats` (sent/replied/follow-ups by
  category/source), follow-up threading (`In-Reply-To`/`References`, `Re:`
  subject, stored `message_id`, simulate default), and env-gated IMAP
  reply-sync (`POST /pro/api/imap/sync`, `POSTLENS_IMAP_LIVE=1` + IMAP env
  vars; mocked tests only, never run live by default). LinkedIn
  scraping/login automation from the spec is intentionally not implemented.
