# How PostLens works

[Watch the 55-second walkthrough](PostLens-Demo.mp4) · [English subtitles](PostLens-Demo.srt)

## A short project introduction

I built PostLens to answer two questions when I read a recruiter’s post. Is this an opening I should follow up on? If it is, what’s worth asking the recruiter?

For example, a post might mention Java and C2C because a recruiter is promoting an available developer. That can look like a job opening in a keyword search. PostLens lets me filter out common candidate listings, check the original wording and draft a reply about a specific part of the job. In the demo, I ask whether the team is building new Spring Boot endpoints or improving existing ones.

## Follow the video

| Time | What happens | How it works |
| --- | --- | --- |
| 00:00–00:05 | Open the inbox | Flask reads 30 fictional posts from a local JSON file. Each post has an ID, author, location, timestamp and text. |
| 00:05–00:10 | Find recent US posts | pandas checks the country and time window. A post needs at least one selected keyword. Twelve posts match the defaults. |
| 00:10–00:15 | Narrow to C2C contracts | C2C means corp-to-corp. The optional filter requires C2C and excludes W2, full-time and common candidate availability phrases. Four sample posts remain. |
| 00:15–00:20 | Search for “ticketing” | The browser looks for the term in the text, location and author. Maya’s Java Developer post in Austin matches. |
| 00:20–00:25 | Save the post | A JavaScript set keeps the selected post IDs in this tab. The Saved view follows the current filters. |
| 00:25–00:30 | Add a name and skills | The profile supplies the values for the reply template. The user can also paste a team template. |
| 00:30–00:35 | Review the suggestion | A sample question about Spring Boot comes from the local dataset. The original post sits beside the reply so the user can check the wording. |
| 00:35–00:40 | Inspect the local API | The Flask version calls `GET /api/posts/1`. Regular expressions find the email, phone, role and company. Flask returns those fields with the author and location as JSON. The offline file shows a built-in copy. |
| 00:40–00:45 | Edit and copy | The user adds a personal introduction and copies the reply. Changing the profile preserves hand-edited drafts. |
| 00:45–00:50 | Export the shortlist | The CSV follows the visible order and includes the post and recruiter details. The profile and draft stay out of the file. |
| 00:50–00:55 | Check the scope | All examples are fictional. PostLens has no LinkedIn login, web scraper or email delivery service. |

## What to mention in a technical discussion

- **Why use a demo clock?** Each startup preserves the sample posts’ relative ages. The 24-hour example stays reproducible even when someone runs the project months later.
- **Where can the rules fail?** Someone could mention W2 while explaining that only C2C is accepted. The simple exclusion rule would miss that opening. The broader search and original text are still available for review.
- **How are results checked?** The 26 automated tests cover keyword boundaries, timestamps, missing fields, extraction, API responses, input errors and CSV output. Run `python -m pytest -q` after setup.

The video uses a synthetic English voice. The time ranges and subtitles are part of the picture, so no player settings are needed.
