"""Turn a post and a short profile into an editable first draft."""

TEMPLATE = """Subject: {role} at {company}

Hi {recruiter_name},

I saw your post about the {role} position at {company}. I work with {my_skills}.

{question}

Thanks,
{my_name}"""

AVAILABILITY = """Subject: {role} opportunities at {company}

Hi {recruiter_name},

Your post mentions an available candidate. Are you also recruiting for any {role} openings? I work with {my_skills} and would be glad to share a project if that's useful.

Thanks,
{my_name}"""


def make_draft(recruiter_name: str, role: str, my_name: str, my_skills: str,
               company="your company", question="", availability=False) -> str:
    """Use the first name and ask one question about the specific post."""
    greeting = recruiter_name.strip().split()
    template = AVAILABILITY if availability else TEMPLATE
    return template.format(
        recruiter_name=greeting[0] if greeting else "there",
        role=role.strip() or "advertised",
        company=company or "your company",
        question=question or "What's the first project the new hire would take on?",
        my_name=my_name.strip(),
        my_skills=my_skills.strip(),
    )
