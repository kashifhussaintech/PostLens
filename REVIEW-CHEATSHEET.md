# PostLens Pro — Review Cheat Sheet (29 Dec 2026, 6 PM)

## One-liner
Free-only internship outreach platform: discovers real openings from free public job boards, deduplicates, extracts recruiter contacts, drafts personalized outreach, generates tailored CV PDFs, and tracks follow-ups — no paid APIs.

## Demo script (5 min)
1. Double-click `Start-PostLens-Pro.cmd` → http://127.0.0.1:5050/pro/
2. Fetch: category = All, source = All → live fetch across 8 sources
3. Filter by category (AI/ML Intern, GenAI Intern, India, Remote-US) and region chips
4. Open a lead → source URL, recruiter email/website extracted, edit fields
5. Draft outreach → JD keyword hook, Edit/Regenerate/Copy/mailto (simulate default)
6. Download tailored CV PDF for that lead
7. Show LinkedIn/Naukri/Indeed/Unstop panel: prefilled search links + paste-a-posting import
8. Stats: per-category/source/region counts, outreach analytics

## Proof numbers (verified live today)
- Live fetch-all: 100 leads added, 0 errors; fetched Greenhouse 4,583 · Ashby 2,721 · Lever 350 · Arbeitnow 300 · Jobicy 100 · RemoteOK 100 · Remotive 90 · Himalayas 20
- Every category has records: AI/ML Eng 35, SWE 30, AI/ML Intern 26, Remote-US 22, Data Scientist 21, GenAI Intern 20, SWE Intern 20, India 17, DS Intern 8
- Regions: remote 56, US 39, India 17
- Samples: Lyft DS Intern (Greenhouse), Snowflake SWE Intern AI/ML (Ashby), OpenAI Applied AI Architect India-Remote (Ashby), Twilio Staff ML Remote-India, CRED Bengaluru (Lever)
- Dedupe verified: re-fetch added 0
- Tests: 76 passed (parsers, dedupe, extractor, ledger, CV PDF, filters, threading, IMAP mocked)

## Architecture
Flask + SQLite + server-rendered UI. Sources: Remotive, Arbeitnow, RemoteOK, Jobicy, Himalayas, Greenhouse (20 boards), Lever, Ashby (15 boards). Dedupe: normalized URL + recruiter email; Do-Not-Contact; Day7/Day14 follow-up gating with threading headers; IMAP reply sync env-gated. Strict C2C-spec filters: bench/hotlist exclusion, non-USA detection, domain mismatch.

## Honest limitations (good answers)
- LinkedIn/Naukri/Indeed/Unstop: no free API + scraping violates ToS → search links + paste/CSV import instead of automated scraping
- Email sending simulate-by-default; live SMTP only via env opt-in with app password
- HF Space deployment files ready (Dockerfile port 7860); public deploy needs account token
- profile.json contact placeholders to fill before real outreach

## Links
GitHub: https://github.com/kashifhussaintech/PostLens
