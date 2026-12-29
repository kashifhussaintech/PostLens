"""Verify that the demo API and its data stay local and read-only."""

import pytest
from app import app


@pytest.fixture
def client():
    """Create a test browser for the local API."""
    return app.test_client()


def test_default_results(client):
    """Check that the default search returns recent US posts in order."""
    result = client.get("/api/posts").get_json()
    assert result["count"] == 12
    assert [item["id"] for item in result["posts"]] == list(range(1, 13))
    assert all("draft" not in row for row in result["posts"])


def test_openings(client):
    """Check both strict filtering and free text search."""
    assert client.get("/api/posts?c2c=1").json["count"] == 4
    result = client.get("/api/posts?keyword=C2C&q=Ticketing").json
    assert result["count"] == 1
    assert result["posts"][0]["matched_keywords"] == ["C2C"]


def test_extraction(client):
    """Compare a single recruiter with the list result."""
    one = client.get("/api/posts/1").json
    assert one["email"] == "maya.brooks@example.com"
    assert one["company"] == "Cedarline Labs"
    assert one["job_title"] == "Java Developer"
    assert one["phone"] == "(512) 555-0101"
    assert client.get("/api/posts/4").json["phone"] == ""


def test_api_errors(client):
    """Reject unknown IDs, unsupported inputs and attempts to post data."""
    assert client.get("/api/posts/999").status_code == 404
    for query in ["hours=0", "keyword=other", "country=unknown", "url=outside"]:
        response = client.get("/api/posts?" + query)
        assert response.status_code == 400 and response.json["error"]
    assert client.post("/api/posts").status_code == 405
