# Job Match

A personal job board that shows only the postings that fit me: AI engineering, applied AI consulting,
forward-deployed engineering and data roles, internships for Summer 2027 and new-grad roles from May 2027.

**Live site:** https://ophyu-maker.github.io/job-match/

## How it works

1. Every morning a GitHub Action ([`update-jobs.yml`](.github/workflows/update-jobs.yml)) runs
   [`scripts/fetch_jobs.py`](scripts/fetch_jobs.py).
2. The script pulls postings from free public feeds listed in [`sources.yml`](sources.yml):
   the Simplify internship and new-grad lists, company boards on Greenhouse, Lever and Ashby, and Remotive.
3. Each posting is scored 0–100 against [`profile.yml`](profile.yml):
   - **Role match (up to 50):** how close the title is to the roles I'm targeting.
   - **Skills (up to 25):** my skills found in the title or description (Python, SQL, PyTorch, LLMs, FastAPI…).
   - **Location (up to 15):** DC / Northern Virginia / Maryland, remote or New York.
   - **Freshness (up to 10):** newer postings rank higher.

   Senior/staff/manager titles, PhD-only and hardware roles, clearance or citizenship-required roles,
   non-US locations and internship terms I can't take are dropped.
4. The matches are written to `docs/jobs.json` and served by GitHub Pages from `docs/`.
   Each card also says which version of my resume to send.

## Changing what counts as a fit

Edit `profile.yml` (roles, skills, locations, exclusions) or `sources.yml` (add a company's board name)
and push. The Action re-runs on every push to those files, or start it by hand from the **Actions** tab.

Run locally:

```bash
pip install -r requirements.txt
python scripts/fetch_jobs.py
python -m http.server -d docs 8000   # then open http://localhost:8000
```
