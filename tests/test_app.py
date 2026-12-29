"""Check the whole flow using Flask's local test client."""

from datetime import timedelta
import csv
import io
import json
import re
from html import unescape

import pytest
import app as demo
from extractor import EMAIL, extract_info


@pytest.fixture
def client():
    """Make a test browser that calls Flask directly without starting a server."""
    return demo.app.test_client()


def test_dataset():
    """Confirm the fictional posts include both old and recent examples."""
    posts = demo.load_posts(demo.DATA_FILE)
    assert len(posts) == posts["id"].nunique() == 30
    ages = demo.DEMO_TIME - posts["posted_at"]
    assert ages.min() < timedelta(hours=24) < ages.max()
    for text in posts["post_text"]:
        info = extract_info(text)
        assert info["job_title"] and info["company"] and info["email"]
        assert all(email.endswith("@example.com") for email in EMAIL.findall(text))


def test_home_and_csv_agree(client):
    """Use the actual export link and compare the order with the screen."""
    page = client.get("/").text
    ids = re.findall(r'<tbody data-id="(\d+)" >', page)
    url = unescape(re.search(r'href="(/export.csv[^"]+)"', page).group(1))
    download = client.get(url)
    rows = list(csv.DictReader(io.StringIO(download.text)))
    assert download.mimetype == "text/csv"
    assert [row["id"] for row in rows] == ids == [str(i) for i in range(1, 13)]
    assert rows[0]["matched_keywords"] == "Java Developer, C2C"
    assert "draft" not in rows[0] and "Subject:" not in download.text


def test_profile_and_c2c(client):
    """Apply the stricter preset and safely display the user's draft details."""
    response = client.post("/", data={"keyword": "C2C", "c2c": "1", "hours": "24",
                                      "your_name": "Alex <Test>", "your_skills": "SQL and Java"})
    assert response.status_code == 200
    assert len(re.findall(r'<tbody data-id="(\d+)" >', response.text)) == 4
    assert "Alex &lt;Test&gt;" in response.text and "Alex <Test>" not in response.text
    assert "Hi Maya," in response.text and "I work with SQL and Java" in response.text
    assert "Subject: Java Developer at Cedarline Labs" in response.text


@pytest.mark.parametrize("url", ["/", "/export.csv"])
def test_bad_form(client, url):
    """Check that both endpoints validate their inputs."""
    for query in ("hours=24", "keyword=C2C&hours=3.2", "keyword=C2C&country=Moon", "keyword=unknown"):
        assert client.get(url + "?" + query).status_code == 400
    assert client.post("/", data={"keyword": "C2C", "your_name": " "}).status_code == 400


def test_empty_results(client):
    """An empty search should display help and still allow a header-only export."""
    query = "?hours=1&country=India&keyword=Bench"
    assert "No matching posts" in client.get("/" + query).text
    assert client.get("/export.csv" + query).text.strip().split(",") == demo.CSV_FIELDS


def test_bad_file(client, tmp_path, monkeypatch):
    """Return a readable error if the file is missing, malformed or has a real domain."""
    path = tmp_path / "example.json"
    monkeypatch.setattr(demo, "DATA_FILE", path)
    assert client.get("/").status_code == 500
    path.write_text("{", encoding="utf-8")
    assert client.get("/").status_code == 500
    post = {"id": 1, "author_name": "Alex", "post_text": "abc@invalid.test",
            "posted_at": "2026-12-18T05:00:00Z", "location": "Remote, US"}
    path.write_text(json.dumps([post]), encoding="utf-8")
    assert client.get("/").status_code == 500


def test_recruiter_question(client):
    """Use the ticketing detail in the matching draft."""
    assert "ticketing APIs" in client.get("/").text


def test_availability_copy(client):
    """Do not treat a candidate listing as a confirmed vacancy."""
    response = client.get("/")
    assert "Are you also recruiting for any QA Engineer openings?" in response.text
    assert "QA Engineer position at Mintstone Data" not in response.text


def test_profile_is_private(client):
    """Keep the profile out of exported data."""
    text = client.get("/export.csv").text
    assert "Alex Morgan" not in text and "question" not in text.splitlines()[0]
