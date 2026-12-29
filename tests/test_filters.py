"""Check each filter against a small, predictable clock."""

from datetime import timedelta
import pandas as pd
import pytest

from filters import country_of, filter_posts, matched_keywords

NOW = pd.Timestamp("2026-12-18T12:00:00Z")


def sample(text="Java Developer", location="Boston, MA, US", age=1):
    """Build one small post with a chosen age in hours."""
    return {"post_text": text, "location": location, "posted_at": NOW - timedelta(hours=age)}


def test_match_any_and_ignore_case():
    """Show all matching labels once, in the order users see them."""
    assert matched_keywords("java DEVELOPER on c2c or C2C, W-2") == ["Java Developer", "C2C", "W2"]
    assert matched_keywords("A full time BENCH sales hotlist") == ["Bench", "Sales", "Full-Time", "Hotlist"]
    assert matched_keywords("Salesforce benchmarking a JavaScript developer") == []


def test_clock_boundaries():
    """Keep the two endpoints but reject older, future and invalid times."""
    posts = pd.DataFrame([sample(age=age) for age in (24, 24.01, -1, 0, 12, 2)])
    posts["posted_at"] = posts["posted_at"].astype(object)
    posts.loc[5, "posted_at"] = "unknown"
    assert filter_posts(posts, now=NOW).index.tolist() == [3, 4, 0]
    assert filter_posts(posts, now=NOW, hours=2).index.tolist() == [3]


def test_country_and_keywords():
    """Use country tags and match either selected keyword."""
    posts = pd.DataFrame([sample("Sales"), sample("W2"), sample("W2", "Toronto, Canada"),
                          sample("C2C"), sample("W2", "Sydney, Australia")])
    assert filter_posts(posts, keywords=["Sales", "W2"], now=NOW).index.tolist() == [0, 1]
    assert len(filter_posts(posts, country="Canada", now=NOW)) == 1
    assert len(filter_posts(posts, country="All", now=NOW)) == 5
    assert country_of("Remote, U.S.A.") == country_of("United States") == "US"


def test_c2c_preset():
    """Separate openings from availability posts without changing the normal filter."""
    posts = pd.DataFrame([sample(text) for text in [
        "C2C Java Developer", "C2C Hotlist", "C2C candidate available", "W2 or C2C",
        "C2C full-time", "on my bench C2C", "Developer for W2"]])
    assert len(filter_posts(posts, now=NOW)) == 7
    assert filter_posts(posts, now=NOW, c2c_only=True).index.tolist() == [0]


@pytest.mark.parametrize("options", [
    {"hours": 0}, {"hours": 169}, {"country": "Mars"}, {"keywords": []}, {"keywords": ["*"]},
])
def test_invalid_filters(options):
    """Reject unexpected inputs before using them."""
    with pytest.raises(ValueError):
        filter_posts(pd.DataFrame([sample()]), **options)
