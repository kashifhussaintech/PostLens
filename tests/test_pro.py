"""PostLens Pro tests: mocked HTTP only, no network, no email sending."""
import io
import json
from datetime import datetime, timedelta, timezone

import pytest

import postlens_pro as pro
from app import app as flask_app


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(pro, "DB_PATH", tmp_path / "pro.db")
    pro.init_db()
    return flask_app.test_client()


REMOTIVE = {"jobs": [
    {"title": "Machine Learning Intern", "company_name": "Acme AI",
     "url": "https://remotive.com/remote-jobs/ml-intern-1",
     "candidate_required_location": "India",
     "description": "<p>Python ML intern. Contact <b>hr@acmeai.com</b> "
                    "logo@cdn.example.com pic@images.png https://acmeai.com/careers</p>"},
    {"title": "Sales Rep", "company_name": "SellCo",
     "url": "https://remotive.com/remote-jobs/sales-1",
     "candidate_required_location": "USA", "description": "<p>Sell things</p>"},
]}
ARBEITNOW = {"data": [
    {"title": "Python Backend Developer", "company_name": "Beta GmbH",
     "url": "https://www.arbeitnow.com/jobs/beta-python", "location": "Berlin",
     "remote": True, "tags": ["python"],
     "description": "<p>Backend python role, jobs@beta.example.org</p>"},
]}


def test_parse_and_extract_junk_filtering():
    leads = pro.parse_remotive(REMOTIVE)
    assert leads[0]["recruiter_email"] == "hr@acmeai.com"  # example.com/png junk skipped
    assert pro.extract_email("a@example.com b@x.png real@corp.io") == "real@corp.io"
    assert pro.relevance_score("ML Intern", "python machine learning", "India", True) > 40
    assert pro.relevance_score("Sales Rep", "sell", "USA", False) < 20


def test_fetch_mocked_and_dedupe(client, monkeypatch):
    def fake_fetch(url):
        return REMOTIVE if "remotive" in url else ARBEITNOW
    monkeypatch.setattr(pro, "fetch_json", fake_fetch)
    r = client.post("/pro/api/fetch", json={"keyword": "python", "source": "all"})
    assert r.status_code == 200
    assert r.json["added"] >= 2 and not r.json["errors"]
    r2 = client.post("/pro/api/fetch", json={"keyword": "python", "source": "all"})
    assert r2.json["added"] == 0  # URL dedupe
    leads = client.get("/pro/api/leads").json
    assert all(l["source_url"].startswith("http") for l in leads)


def test_manual_lead_email_dedupe_and_edit(client):
    body = {"company": "Acme", "title": "ML Intern", "source_url": "https://acme.com/j/1",
            "recruiter_email": "HR@Acme.com", "description": "python intern"}
    assert client.post("/pro/api/leads", json=body).status_code == 201
    assert client.post("/pro/api/leads", json=body).status_code == 409  # duplicate URL
    dup = {**body, "source_url": "https://acme.com/j/2", "title": "Data Intern"}
    assert client.post("/pro/api/leads", json=dup).status_code == 201
    leads = client.get("/pro/api/leads").json
    assert any(l["is_duplicate_email"] for l in leads)  # same email flagged
    lid = leads[0]["id"]
    r = client.patch(f"/pro/api/leads/{lid}", json={"recruiter_name": "Priya", "regenerate_draft": True})
    assert r.status_code == 200 and "Priya" in r.json["email_draft"]


def test_csv_import(client):
    csv_text = ("title,company,source_url,recruiter_email,location,description\n"
                "AI Intern,Gamma,https://gamma.io/j1,hr@gamma.io,Hyderabad,llm python intern\n"
                "AI Intern,Gamma,https://gamma.io/j1,hr@gamma.io,Hyderabad,duplicate row\n")
    r = client.post("/pro/api/import", data={"file": (io.BytesIO(csv_text.encode()), "leads.csv")},
                    content_type="multipart/form-data")
    assert r.json == {"found": 2, "added": 1, "duplicates": 1}


def test_outreach_ledger_blocks_duplicates_and_dnc(client):
    client.post("/pro/api/leads", json={"company": "Acme", "title": "ML Intern",
                                        "source_url": "https://acme.com/j/9",
                                        "recruiter_email": "hr@acme.com"})
    lid = client.get("/pro/api/leads").json[0]["id"]
    r = client.post(f"/pro/api/leads/{lid}/outreach", json={"kind": "initial", "mode": "simulate"})
    assert r.status_code == 201 and "simulate" in r.json["result"]
    r = client.post(f"/pro/api/leads/{lid}/outreach", json={"kind": "initial", "mode": "simulate"})
    assert r.status_code == 409 and r.json["result"] == "Already contacted"
    # Day7 follow-up too early -> Waiting; after 8 days -> Ready (unit-level clock)
    assert pro.ledger_decision("hr@acme.com", "followup7") == "Waiting"
    later = datetime.now(timezone.utc) + timedelta(days=8)
    assert pro.ledger_decision("hr@acme.com", "followup7", now=later) == "Ready"
    assert pro.record_outreach(lid, "hr@acme.com", "followup7", now=later).startswith("Recorded")
    assert pro.ledger_decision("hr@acme.com", "followup7", now=later) == "Reminder already sent"
    client.post("/pro/api/do-not-contact", json={"email": "block@acme.com"})
    assert pro.ledger_decision("block@acme.com", "initial") == "Do not contact"
    # Live SMTP refused without env opt-in
    r = client.post(f"/pro/api/leads/{lid}/outreach",
                    json={"kind": "followup14", "mode": "live", "email": "other@acme.com"})
    assert r.status_code in (403, 409)


def test_cv_pdf_valid_one_page(client):
    client.post("/pro/api/leads", json={"company": "Acme AI", "title": "Machine Learning Intern",
                                        "source_url": "https://acme.com/j/cv",
                                        "description": "python machine learning llm flask sql intern"})
    lid = client.get("/pro/api/leads").json[0]["id"]
    r = client.get(f"/pro/api/cv/{lid}.pdf")
    assert r.status_code == 200 and r.data.startswith(b"%PDF")
    assert r.data.count(b"/Type /Page") - r.data.count(b"/Type /Pages") == 1


def test_dashboard_and_export(client):
    assert client.get("/pro/").status_code == 200
    assert b"PostLens" in client.get("/pro/").data
    r = client.get("/pro/api/export.csv")
    assert r.status_code == 200 and b"Source URL" in r.data
