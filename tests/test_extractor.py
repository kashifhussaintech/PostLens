"""Examples of labeled, sentence-style and incomplete posts."""

import pytest
from extractor import extract_info


def test_labeled_contact():
    """Read a title, company and contact details separated by lines and bars."""
    post = "Role: Java Developer | Company: Green Hill\nEli+jobs@example.com, (512) 555-0102"
    assert extract_info(post) == {
        "job_title": "Java Developer", "company": "Green Hill",
        "email": "eli+jobs@example.com", "phone": "(512) 555-0102",
    }


def test_sentence():
    """Recognize a hiring sentence and keep the international phone prefix."""
    post = "Hiring an ML Engineer at Pine & Seed. Call +1 206 555 0101."
    result = extract_info(post)
    assert result["job_title"] == "ML Engineer"
    assert result["company"] == "Pine & Seed"
    assert result["phone"] == "+1 206 555 0101"
    assert result["email"] == ""


def test_missing_fields():
    """Show blanks for missing information and reject non-text input."""
    assert not any(extract_info("No details yet.").values())
    with pytest.raises(ValueError):
        extract_info(None)
