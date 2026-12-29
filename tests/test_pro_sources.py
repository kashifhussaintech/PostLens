"""New sources/categories/manual-site tests: mocked HTTP only, no network."""
import pytest

import postlens_pro as pro
from app import app as flask_app


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(pro, "DB_PATH", tmp_path / "pro.db")
    pro.init_db()
    return flask_app.test_client()


def test_category_mapping_and_location():
    assert "ai-ml-intern" in pro.classify_lead(
        "Machine Learning Intern", "python", "Hyderabad, India", False)
    cats = pro.classify_lead("Generative AI Intern", "llm agents", "Remote - US", True)
    assert "genai-intern" in cats and "remote-us" in cats
    assert "data-science-intern" in pro.classify_lead("Data Science Intern", "", "Pune", False)
    assert "swe-intern" in pro.classify_lead("Software Engineering Intern", "", "Bangalore", False)
    assert "ai-ml-engineer" in pro.classify_lead("Machine Learning Engineer", "", "San Francisco, CA", False)
    assert "data-scientist" in pro.classify_lead("Data Scientist", "", "Remote", True)
    assert "software-engineer" in pro.classify_lead("Backend Software Engineer", "", "Austin, TX", False)
    assert "india" in pro.classify_lead("Software Engineer", "", "Bengaluru, India", False)
    assert pro.parse_location("Remote - US", True) == ("United States", "Remote (US)")
    assert pro.parse_location("Hyderabad, India", False)[0] == "India"
    assert pro.parse_location("Worldwide", True) == ("Worldwide", "Worldwide")
    assert pro.normalize_category("AI/ML Intern") == "ai-ml-intern"
    assert pro.normalize_category("nope") is None


def test_new_source_parsers():
    gh = pro.parse_greenhouse({"jobs": [{
        "title": "Software Engineer Intern", "company_name": "Anthropic",
        "absolute_url": "https://job-boards.greenhouse.io/anthropic/jobs/1",
        "location": {"name": "San Francisco, CA"}}]}, "anthropic", "Anthropic")
    assert gh[0]["source"] == "Greenhouse" and gh[0]["company"] == "Anthropic"

    lv = pro.parse_lever([{
        "text": "Machine Learning Engineer", "hostedUrl": "https://jobs.lever.co/palantir/1",
        "categories": {"location": "New York, NY", "team": "AI"},
        "descriptionPlain": "python ml, contact ai@palantir.example.com or jobs@palantir.com",
        "workplaceType": "hybrid"}], "palantir", "Palantir")
    assert lv[0]["source"] == "Lever" and lv[0]["recruiter_email"] == "jobs@palantir.com"

    ash = pro.parse_ashby({"jobs": [{
        "title": "Data Scientist", "jobUrl": "https://jobs.ashbyhq.com/openai/1",
        "location": "San Francisco", "isRemote": False,
        "descriptionPlain": "statistics python"}]}, "openai", "OpenAI")
    assert ash[0]["source"] == "Ashby" and ash[0]["company"] == "OpenAI"

    rok = pro.parse_remoteok([
        {"last_updated": 1, "legal": "terms"},
        {"position": "AI Engineer", "company": "Acme", "location": "US Only",
         "url": "https://remoteok.com/remote-jobs/1", "tags": ["ai"],
         "description": "<p>llm python</p>"}])
    assert len(rok) == 1 and rok[0]["source"] == "RemoteOK"

    job = pro.parse_jobicy({"jobs": [{
        "jobTitle": "Software Engineer", "companyName": "Beta", "jobGeo": "USA",
        "url": "https://jobicy.com/jobs/1", "jobDescription": "<p>python</p>",
        "jobIndustry": ["Software"], "jobType": ["Full-Time"]}]})
    assert job[0]["source"] == "Jobicy" and job[0]["location"] == "USA"

    him = pro.parse_himalayas({"jobs": [{
        "title": "Data Science Intern", "companyName": "Gamma",
        "applicationLink": "https://himalayas.app/jobs/1",
        "locationRestrictions": ["India"], "description": "<p>python</p>",
        "categories": ["Data"], "seniority": ["Entry-level"]}]})
    assert him[0]["source"] == "Himalayas" and him[0]["location"] == "India"

    # Defensive: wrong shapes yield no leads, no crashes
    for parser in (pro.parse_greenhouse, pro.parse_lever, pro.parse_ashby,
                   pro.parse_remoteok, pro.parse_jobicy, pro.parse_himalayas):
        assert parser({"unexpected": True}) == [] or parser([]) == []


def test_manual_search_links():
    links = pro.manual_search_links("all")
    assert set(links) == set(pro.CATEGORIES)
    for meta in links.values():
        assert set(meta["links"]) == {"LinkedIn", "Naukri", "Indeed", "Unstop"}
        assert meta["links"]["LinkedIn"].startswith("https://www.linkedin.com/jobs/search/?keywords=")
        assert meta["links"]["Naukri"].startswith("https://www.naukri.com/")
        assert "/jobs?q=" in meta["links"]["Indeed"]
        assert meta["links"]["Unstop"].startswith("https://unstop.com/")
    assert "in.indeed.com" in links["india"]["links"]["Indeed"]
    assert "f_WT=2" in links["remote-us"]["links"]["LinkedIn"]


def test_paste_lead_extracts_and_labels_manual(client):
    r = client.post("/pro/api/leads/paste", json={
        "site": "LinkedIn", "company": "Acme AI", "title": "GenAI Intern",
        "source_url": "https://www.linkedin.com/jobs/view/123",
        "location": "Hyderabad, India",
        "description": "LLM intern role. Apply via hr@acmeai.com or https://acmeai.com/careers"})
    assert r.status_code == 201 and r.json["source"] == "Manual-LinkedIn"
    lead = client.get("/pro/api/leads").json[0]
    assert lead["recruiter_email"] == "hr@acmeai.com"
    assert lead["website"] == "https://acmeai.com"
    assert "genai-intern" in lead["categories"] and lead["country"] == "India"
    # duplicate URL blocked; missing fields rejected
    assert client.post("/pro/api/leads/paste", json={
        "site": "Naukri", "company": "Acme AI", "title": "GenAI Intern",
        "source_url": "https://www.linkedin.com/jobs/view/123"}).status_code == 409
    assert client.post("/pro/api/leads/paste", json={"site": "Indeed"}).status_code == 400


def test_fetch_category_all_mocked(client, monkeypatch):
    def fake_fetch(url):
        if "remotive" in url:
            return {"jobs": [
                {"title": "Machine Learning Intern", "company_name": "Acme",
                 "url": "https://remotive.com/j/ml-intern", "candidate_required_location": "India",
                 "description": "python machine learning intern llm"},
                {"title": "Data Scientist", "company_name": "Beta",
                 "url": "https://remotive.com/j/ds", "candidate_required_location": "USA",
                 "description": "data science python"}]}
        if "greenhouse" in url:
            return {"jobs": [{"title": "Software Engineering Intern",
                              "absolute_url": "https://boards.greenhouse.io/x/jobs/1",
                              "location": {"name": "New York, NY"}}]}
        if "ashbyhq" in url:
            return {"jobs": [{"title": "Machine Learning Engineer",
                              "jobUrl": "https://jobs.ashbyhq.com/x/1",
                              "location": "San Francisco, CA", "isRemote": True,
                              "descriptionPlain": "machine learning python"}]}
        if "remoteok" in url:
            return [{"legal": "x"}, {"position": "Software Engineer", "company": "Gamma",
                    "location": "US Only", "url": "https://remoteok.com/j/1",
                    "tags": ["python"], "description": "backend python"}]
        return {} if "lever" not in url else []

    monkeypatch.setattr(pro, "fetch_json", fake_fetch)
    r = client.post("/pro/api/fetch", json={"category": "all", "source": "all"})
    assert r.status_code == 200 and not r.json["errors"]
    assert r.json["added"] >= 4
    assert r.json["db_by_category"]["ai-ml-intern"] >= 1
    assert r.json["db_by_category"]["swe-intern"] >= 1
    assert r.json["db_by_category"]["remote-us"] >= 1
    # dedupe on re-fetch
    assert client.post("/pro/api/fetch",
                       json={"category": "all", "source": "all"}).json["added"] == 0
    # manual sites are not fetchable sources
    assert client.post("/pro/api/fetch",
                       json={"category": "all", "source": "linkedin"}).status_code == 400
    assert client.post("/pro/api/fetch",
                       json={"category": "bogus"}).status_code == 400


def test_stats_and_filters(client):
    client.post("/pro/api/leads/paste", json={
        "site": "Unstop", "company": "Acme", "title": "Data Science Intern",
        "source_url": "https://unstop.com/j/1", "location": "Pune, India",
        "description": "data science python intern"})
    client.post("/pro/api/leads", json={
        "company": "Beta", "title": "Software Engineer",
        "source_url": "https://beta.com/j/1", "location": "Remote - US",
        "remote": True, "description": "python backend"})
    stats = client.get("/pro/api/stats").json
    assert stats["total"] == 2
    assert stats["by_category"]["data-science-intern"]["count"] == 1
    assert stats["by_category"]["india"]["count"] == 1
    assert stats["by_region"]["us"] == 1 and stats["by_region"]["india"] == 1
    assert stats["by_source"]["Manual-Unstop"] == 1
    assert len(client.get("/pro/api/leads?category=india").json) == 1
    assert len(client.get("/pro/api/leads?region=us").json) == 1
    assert len(client.get("/pro/api/leads?source=Manual-Unstop").json) == 1
    links = client.get("/pro/api/search-links?category=india").json
    assert links["manual_only"] is True and "india" in links["categories"]
    html = client.get("/pro/").data
    assert b"All categories" in html and b"Naukri" in html and b"Paste-a-posting" in html


def test_classify_excludes_non_technical_titles():
    assert pro.classify_lead("Sales Development Representative Intern",
                             "sell our llm ai platform", "Atlanta", False) == []
    assert pro.classify_lead("Product Design Intern", "generative ai llm",
                             "New York", False) == []
    assert pro.classify_lead("Senior HR Business Partner, India (Mumbai/ Bangalore)",
                             "ai company", "Mumbai, India", False) == []
    assert pro.classify_lead("Sales Manager, Large Enterprise", "ai",
                             "Mumbai, India", False) == []


def test_strict_filters_and_usa_detection():
    assert pro.strict_filter_reason({"title": "Java Developer",
        "description": "hotlist - candidate available on my bench"})
    assert pro.strict_filter_reason({"title": "QA Engineer", "description": "python"})
    assert pro.strict_filter_reason({"title": "Salesforce Developer", "description": ""})
    assert pro.strict_filter_reason({"title": "ML Engineer",
        "description": "python llm"}) is None
    assert pro.is_usa_job("Dallas, TX") and pro.is_usa_job("Remote - US")
    assert not pro.is_usa_job("Pune, India") and not pro.is_usa_job("Toronto, Canada")


def test_jd_keyword_hook_in_draft(client):
    text = "Python Python Flask SQL machine learning LLM python"
    assert pro.extract_jd_keywords(text)[0] == "Python"
    assert "Python" in pro.jd_hook_sentence(text)
    client.post("/pro/api/leads", json={
        "company": "Acme", "title": "ML Intern", "source_url": "https://acme.com/j/hook",
        "description": "python flask sql llm machine learning intern"})
    draft = client.get("/pro/api/leads").json[0]["email_draft"]
    assert "maps directly to what you are looking for" in draft


def test_threading_headers_and_analytics(client):
    client.post("/pro/api/leads/paste", json={
        "site": "LinkedIn", "company": "Acme", "title": "AI Intern",
        "source_url": "https://www.linkedin.com/jobs/view/9",
        "location": "Hyderabad, India",
        "description": "llm intern, hr@acme.com"})
    lid = client.get("/pro/api/leads").json[0]["id"]
    r = client.post(f"/pro/api/leads/{lid}/outreach",
                    json={"kind": "initial", "mode": "simulate"})
    assert r.status_code == 201 and r.json["message_id"].startswith("<")
    headers = pro.build_followup_headers("hr@acme.com")
    assert headers["In-Reply-To"] == r.json["message_id"]
    assert headers["References"] == r.json["message_id"]
    assert headers["Subject"].startswith("Re: Application for AI Intern")
    stats = client.get("/pro/api/stats").json
    assert stats["outreach"]["sent"] == 1
    assert stats["outreach"]["by_source"]["Manual-LinkedIn"]["sent"] == 1


class FakeIMAP:
    def select(self, box, readonly=False):
        return ("OK", [b"1"])

    def search(self, charset, criteria):
        return ("OK", [b"1 2"])

    def fetch(self, mid, spec):
        sender = b"From: Recruiter <hr@acme.com>\r\n\r\n" if mid == b"1" \
            else b"From: Other <x@other.com>\r\n\r\n"
        return ("OK", [(b"1 (BODY[HEADER])", sender)])


def test_imap_reply_sync_mocked_and_env_gated(client, monkeypatch):
    monkeypatch.delenv("POSTLENS_IMAP_LIVE", raising=False)
    assert pro.check_replies()["enabled"] is False
    assert client.post("/pro/api/imap/sync").status_code == 403
    client.post("/pro/api/leads", json={
        "company": "Acme", "title": "ML Intern", "source_url": "https://acme.com/j/imap",
        "recruiter_email": "hr@acme.com", "description": "python intern"})
    result = pro.check_replies(imap_client=FakeIMAP())
    assert result == {"enabled": True, "scanned": 2, "matched": 1}
    assert client.get("/pro/api/leads").json[0]["status"] == "Replied"
    assert client.get("/pro/api/stats").json["outreach"]["replied"] == 1
