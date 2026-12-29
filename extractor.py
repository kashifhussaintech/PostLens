"""Find contact details in the three formats used by the sample posts."""

import re

EMAIL = re.compile(r"[\w.%+-]+@[\w.-]+\.[a-zA-Z]{2,}")
PHONE = re.compile(r"(?<!\d)(?:\+?1[ .-]?)?(?:\(\d{3}\)|\d{3})[ .-]?\d{3}[ .-]?\d{4}(?!\d)")
TITLE = re.compile(r"(?:role|position|job title|title)\s*:\s*([^|\n;]+)", re.I)
COMPANY = re.compile(r"(?:company|employer)\s*:\s*([^|\n;]+)", re.I)
HIRING = re.compile(r"hiring\s+(?:an?\s+)?(.+?)\s+at\s+([^.|\n;]+)", re.I)


def extract_info(text: str) -> dict:
    """Read one post. Use empty strings for any missing fields."""
    if not isinstance(text, str):
        raise ValueError("A post must be plain text.")
    email = EMAIL.search(text)
    phone = PHONE.search(text)
    title = TITLE.search(text)
    company = COMPANY.search(text)
    role = title.group(1).strip() if title else ""
    employer = company.group(1).strip() if company else ""

    # A sentence such as "Hiring a Developer at Cedar." has no labels.
    sentence = HIRING.search(text)
    if sentence:
        role = role or sentence.group(1).strip()
        employer = employer or sentence.group(2).strip()

    return {
        "email": email.group().lower() if email else "",
        "phone": phone.group() if phone else "",
        "job_title": role,
        "company": employer,
    }
