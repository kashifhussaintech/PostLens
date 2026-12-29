"""Small rules for matching local posts, with a clock we can set in tests."""

from datetime import timedelta
import re
import pandas as pd

KEYWORDS = ("Java Developer", "C2C", "Bench", "Sales", "W2", "Full-Time", "Hotlist")
COUNTRIES = ("US", "Australia", "Canada", "India", "UK", "All")
PATTERNS = {
    "Java Developer": r"java\s+developer",
    "W2": r"w[ -]?2",
    "Full-Time": r"full[ -]?time",
}
MARKETING = r"\b(?:hotlist|bench|available consultants?|candidate available|marketing my consultant)\b"


def matched_keywords(text: str, keywords=KEYWORDS) -> list[str]:
    """Find whole words, so Sales will not match Salesforce."""
    found = []
    for word in keywords:
        pattern = PATTERNS.get(word, re.escape(word))
        if re.search(rf"\b{pattern}\b", text, re.I):
            found.append(word)
    return found


def country_of(location: str) -> str:
    """Read the final comma-separated field, which is the sample's country."""
    country = location.split(",")[-1].strip().upper().replace(".", "")
    if country in {"US", "USA", "UNITED STATES", "UNITED STATES OF AMERICA"}:
        return "US"
    return country


def filter_posts(posts: pd.DataFrame, keywords=KEYWORDS, hours=24, country="US",
                 c2c_only=False, now=None) -> pd.DataFrame:
    """Keep recent rows matching any selected keyword and the chosen country."""
    if not keywords or not set(keywords).issubset(KEYWORDS):
        raise ValueError("Choose at least one of the listed keywords.")
    if type(hours) is not int or not 1 <= hours <= 168:
        raise ValueError("Enter a whole number of hours from 1 to 168.")
    if country not in COUNTRIES:
        raise ValueError("Choose a country from the list.")

    end = pd.Timestamp.now(tz="UTC") if now is None else pd.to_datetime(now, utc=True)
    start = end - timedelta(hours=hours)
    rows = posts.copy()
    rows["posted_at"] = pd.to_datetime(rows["posted_at"], utc=True, errors="coerce", format="mixed")
    rows = rows.loc[rows["posted_at"].between(start, end)].copy()
    if country != "All":
        rows = rows.loc[rows["location"].map(country_of) == country.upper()].copy()

    # The optional preset narrows the normal selection to advertised C2C openings.
    if c2c_only:
        text = rows["post_text"]
        rows = rows.loc[text.str.contains(r"\bC2C\b", case=False)
                        & ~text.str.contains(MARKETING, case=False)
                        & ~text.str.contains(r"\b(?:full[ -]?time|w[ -]?2)\b", case=False)].copy()

    rows["matched_keywords"] = [matched_keywords(text, keywords) for text in rows["post_text"]]
    matches = rows.loc[rows["matched_keywords"].map(len) > 0]
    return matches.sort_values("posted_at", ascending=False)
