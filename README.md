# Job Match

A personal job board: AI Engineer and ML Engineer internships and entry-level roles (plus applied AI,
LLM/GenAI, AI evaluation, AI solutions and ML-focused data science roles), filtered for visa eligibility
and scored against my profile. Refreshed at 6 AM and 12 PM Eastern by GitHub Actions.

**Dashboard:** https://ophyu-maker.github.io/job-match/

## What it does

1. [`scripts/fetch_jobs.py`](scripts/fetch_jobs.py) pulls postings from the sources in [`sources.yml`](sources.yml):
   employers' own boards (Greenhouse, Lever, Ashby, Workday, university PeopleAdmin sites), the Simplify
   internship and new-grad lists, and Remotive. Not used: LinkedIn, USAJOBS, and sites that need a login.
2. Each posting goes through the rules below, then gets a 0–100 score. Only roles scoring above 60 are kept.
3. Results go to `docs/jobs.json`, which the dashboard (`docs/dashboard.html`) displays.

### Visa and sponsorship rules

- **Every posting:** dropped if it requires U.S. citizenship, permanent residency, a security clearance or clearance eligibility.
- **Full-time:** dropped if it says no sponsorship, or requires work authorization without sponsorship now or in the future.
- **Internships:** dropped only if they require citizenship/permanent residency or explicitly exclude F-1, CPT or OPT students.
  A "no H-1B sponsorship" line alone keeps the internship, tagged **NO-H1B**.
- **Flags**, in ranking order:
  - **CAP-EXEMPT**: the employer is a university or college, or the posting says it is cap-exempt.
  - **SPONSORS + E-VERIFY**, **SPONSORS**: the employer has certified H-1B Labor Condition Applications in the
    U.S. Department of Labor's disclosure data ([`scripts/sponsors.py`](scripts/sponsors.py), refreshed monthly),
    or the posting says it sponsors.
  - **E-VERIFY**: the posting itself mentions E-Verify. (E-Verify's employer search has no download, so it can't be checked automatically.)
  - **UNKNOWN**: nothing official found. Shown, ranked last before NO-H1B.
  - **NO-H1B**: internship whose posting says it won't sponsor H-1B.
- **ENROLLMENT CHECK**: the internship asks you to be returning to school or graduating later than May 2027.
- **TIMING**: the internship runs after graduation, so it would be on post-completion OPT rather than CPT.

### Score (0–100)

Role match up to 45 (AI Engineer first, ML Engineer second) · required qualifications met vs. gaps up to 25 ·
location (DC/VA/MD, remote, NYC) up to 10 · level (internship/entry 10, mid-level 0) · freshness up to 5 ·
dream employer +5. Preferred qualifications don't count against a role.

## Private data stays in your browser

Key dates (OPT, STEM OPT, H-1B registration, visa expiry) and the application tracker are stored in the
browser's local storage only, never in this repository. Use **Download applications.xlsx** on the
Applications tab to keep the permanent Excel record (ACTIVE, INACTIVE and one history sheet per year), and
**Import .xlsx** to load it back on another computer.

## Changing what counts as a fit

Edit [`profile.yml`](profile.yml) (roles, skills, locations, dream employers, never-show list, exclusions) or
`sources.yml` (add an employer's job board), then push. Jobs re-run on every push to those files; you can also
start a run from the **Actions** tab.

Run locally:

```bash
pip install -r requirements.txt
python scripts/sponsors.py        # optional, builds data/h1b_sponsors.json (downloads ~hundreds of MB)
python scripts/fetch_jobs.py
python -m http.server -d docs 8000   # then open http://localhost:8000
```
