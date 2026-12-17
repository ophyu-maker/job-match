"""Fetch job postings from public feeds, score each against profile.yml, and write docs/jobs.json.

Run from the repository root:  python scripts/fetch_jobs.py
"""

from __future__ import annotations

import html
import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import requests
import yaml

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "jobs.json"
HEADERS = {"User-Agent": "job-match/1.0 (personal job board)"}
TIMEOUT = 30

US_STATES = set(
    "AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY "
    "NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY DC".split()
)
US_WORDS = ("united states", "usa", "u.s.", " us", "remote in us", "nationwide")
NON_US_WORDS = (
    "canada", "united kingdom", " uk", "london", "india", "germany", "france", "ireland", "singapore",
    "japan", "australia", "mexico", "brazil", "netherlands", "spain", "poland", "israel", "china",
    "toronto", "vancouver", "montreal", "bangalore", "bengaluru", "dublin", "berlin", "paris", "tokyo",
    "sydney", "zurich", "switzerland", "korea", "taiwan", "philippines", "argentina", "colombia", "emea",
    "europe", "apac", "latam", "mumbai", "hyderabad", "pune", "delhi", "stockholm", "sweden", "amsterdam",
    "dubai", "middle east", "seoul", "munich", "warsaw", "tel aviv", "sao paulo", "são paulo", "madrid",
    "milan", "italy", "denmark", "copenhagen", "norway", "finland", "belgium", "austria", "uae", "saudi",
    "riyadh", "qatar", "hong kong", "malaysia", "indonesia", "vietnam", "thailand", "new zealand",
    "south africa", "nigeria", "kenya", "egypt", "turkey", "portugal", "lisbon", "prague", "czech",
    "romania", "hungary", "greece", "chile", "peru", "costa rica", "ontario", "quebec", "british columbia",
    "alberta", "edinburgh", "manchester", "cambridge, uk", "oxford", "abu dhabi", "doha", "shanghai",
    "beijing", "shenzhen", "taipei", "osaka", "melbourne", "auckland", "krakow", "kraków", "bucharest",
)


@dataclass
class Job:
    title: str
    company: str
    url: str
    locations: list[str]
    source: str
    type: str = "Full-time"
    posted: str | None = None  # ISO date
    description: str = ""
    terms: list[str] = field(default_factory=list)
    sponsorship: str = ""
    # filled in by scoring
    score: int = 0
    reasons: list[str] = field(default_factory=list)
    resume: str = ""


# ---------------------------------------------------------------- fetching

def get_json(url: str, **params):
    r = requests.get(url, params=params or None, headers=HEADERS, timeout=TIMEOUT)
    r.raise_for_status()
    return r.json()


def strip_html(text: str) -> str:
    text = html.unescape(text or "")
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def iso_from_epoch(seconds) -> str | None:
    try:
        return datetime.fromtimestamp(float(seconds), tz=timezone.utc).date().isoformat()
    except (TypeError, ValueError, OSError):
        return None


def iso_from_text(value) -> str | None:
    return value[:10] if isinstance(value, str) and len(value) >= 10 else None


def fetch_simplify(entry: dict) -> list[Job]:
    jobs = []
    for x in get_json(entry["url"]):
        if not x.get("active") or not x.get("is_visible", True):
            continue
        jobs.append(Job(
            title=x.get("title", ""),
            company=x.get("company_name", ""),
            url=x.get("url", ""),
            locations=x.get("locations") or [],
            source="Simplify list",
            type=entry.get("type", "Full-time"),
            posted=iso_from_epoch(x.get("date_posted")),
            terms=x.get("terms") or [],
            sponsorship=x.get("sponsorship") or "",
            description=x.get("category") or "",
        ))
    return jobs


def fetch_greenhouse(board: str) -> list[Job]:
    data = get_json(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs", content="true")
    company = board
    jobs = []
    for x in data.get("jobs", []):
        company = x.get("company_name") or company
        jobs.append(Job(
            title=x.get("title", ""),
            company=company,
            url=x.get("absolute_url", ""),
            locations=[(x.get("location") or {}).get("name", "")],
            source="Greenhouse",
            posted=iso_from_text(x.get("first_published") or x.get("updated_at")),
            description=strip_html(x.get("content", "")),
        ))
    return jobs


def fetch_lever(company: str) -> list[Job]:
    jobs = []
    for x in get_json(f"https://api.lever.co/v0/postings/{company}", mode="json"):
        cats = x.get("categories") or {}
        locs = cats.get("allLocations") or [cats.get("location", "")]
        jobs.append(Job(
            title=x.get("text", ""),
            company=company.capitalize(),
            url=x.get("hostedUrl", ""),
            locations=[l for l in locs if l],
            source="Lever",
            type=cats.get("commitment") or "Full-time",
            posted=iso_from_epoch((x.get("createdAt") or 0) / 1000),
            description=x.get("descriptionPlain", "") + " " + strip_html(
                " ".join(l.get("content", "") for l in x.get("lists", []))),
        ))
    return jobs


def fetch_ashby(board: str) -> list[Job]:
    data = get_json(f"https://api.ashbyhq.com/posting-api/job-board/{board}", includeCompensation="false")
    jobs = []
    for x in data.get("jobs", []):
        if x.get("isListed") is False:
            continue
        locs = [x.get("location", "")] + [s.get("location", "") for s in x.get("secondaryLocations") or []]
        if x.get("isRemote"):
            locs.append("Remote")
        jobs.append(Job(
            title=x.get("title", ""),
            company=board.capitalize(),
            url=x.get("jobUrl", ""),
            locations=[l for l in locs if l],
            source="Ashby",
            type=x.get("employmentType") or "Full-time",
            posted=iso_from_text(x.get("publishedAt")),
            description=x.get("descriptionPlain") or strip_html(x.get("descriptionHtml", "")),
        ))
    return jobs


def fetch_remotive(term: str) -> list[Job]:
    data = get_json("https://remotive.com/api/remote-jobs", search=term, limit=100)
    return [Job(
        title=x.get("title", ""),
        company=x.get("company_name", ""),
        url=x.get("url", ""),
        locations=[f"Remote ({x.get('candidate_required_location') or 'anywhere'})"],
        source="Remotive",
        type=(x.get("job_type") or "full_time").replace("_", "-").capitalize(),
        posted=iso_from_text(x.get("publication_date")),
        description=strip_html(x.get("description", "")),
    ) for x in data.get("jobs", [])]


def fetch_all(sources: dict) -> tuple[list[Job], list[str]]:
    tasks = (
        [(f"simplify {e.get('type')}", fetch_simplify, e) for e in sources.get("simplify", [])]
        + [(f"greenhouse:{b}", fetch_greenhouse, b) for b in sources.get("greenhouse", [])]
        + [(f"lever:{b}", fetch_lever, b) for b in sources.get("lever", [])]
        + [(f"ashby:{b}", fetch_ashby, b) for b in sources.get("ashby", [])]
        + [(f"remotive:{t}", fetch_remotive, t) for t in sources.get("remotive_search", [])]
    )

    def run(task):
        name, fn, arg = task
        try:
            jobs = fn(arg)
            print(f"  ok    {name}: {len(jobs)} postings")
            return jobs, None
        except Exception as exc:  # one broken feed must not stop the rest
            print(f"  FAIL  {name}: {exc}")
            return [], f"{name}: {exc.__class__.__name__}"

    jobs, failures = [], []
    with ThreadPoolExecutor(max_workers=8) as pool:
        for found, err in pool.map(run, tasks):
            jobs.extend(found)
            if err:
                failures.append(err)
    return jobs, failures


# ---------------------------------------------------------------- scoring

def contains(text: str, phrase: str) -> bool:
    return phrase.lower() in text


US_CITIES = ("washington", "new york", "san francisco", "seattle", "boston", "austin", "chicago", "virginia",
             "maryland", "california", "texas", "los angeles", "denver", "atlanta", "palo alto", "mountain view")


def is_us(loc: str) -> bool:
    low = f" {loc.lower()} "
    state = re.search(r",\s*([A-Z]{2})\b", loc)
    return bool((state and state.group(1) in US_STATES)
                or any(w in low for w in US_WORDS) or any(c in low for c in US_CITIES))


def is_non_us(text: str) -> bool:
    low = f" {text.lower()} "
    return any(w in low for w in NON_US_WORDS) or bool(re.match(r"\s*[A-Z]{2}-", text) and not text.startswith("US-"))


def location_ok(job: Job) -> bool:
    """US (or US-remote) jobs only. A bare "Remote" counts only if nothing else points abroad."""
    if is_non_us(job.title):
        return False
    if any(is_us(l) for l in job.locations if not is_non_us(l)):
        return True
    return not any(is_non_us(l) for l in job.locations)


def score_job(job: Job, profile: dict) -> bool:
    """Fill in score, reasons and resume. Return False if the job should be dropped."""
    title = f" {job.title.lower()} "
    desc = f" {job.description.lower()} "
    blob = title + desc + job.sponsorship.lower()

    if any(contains(title, w) for w in profile.get("exclude_title", [])):
        return False
    if any(contains(blob, w) for w in profile.get("exclude_text", [])):
        return False
    if profile.get("us_only") and not location_ok(job):
        return False
    if job.type == "Internship" or contains(title, "intern"):
        job.type = "Internship"
        allowed = set(profile.get("internship_terms", []))
        if job.terms and allowed and not allowed.intersection(job.terms):
            return False

    reasons = []
    # 1) role match, up to 50
    role = max(profile["target_roles"], key=lambda r: r["weight"] if contains(title, r["phrase"]) else -1)
    role_pts = role["weight"] if contains(title, role["phrase"]) else 0
    if role_pts:
        reasons.append(f"role: {role['phrase'].strip()}")

    # 2) skills, up to 25 (title hits 5, description hits 2.5)
    skill_pts, hit = 0.0, []
    for s in profile.get("skills", []):
        if contains(title, s):
            skill_pts += 5
            hit.append(s.strip())
        elif contains(desc, s):
            skill_pts += 2.5
            hit.append(s.strip())
    skill_pts = min(skill_pts, 25)
    if hit:
        reasons.append("skills: " + ", ".join(hit[:8]))

    # 3) location, up to 15
    locs = " | ".join(job.locations).lower()
    loc_pts = 15 if any(p in locs for p in profile.get("preferred_locations", [])) else 5
    if loc_pts == 15:
        reasons.append("preferred location")

    # 4) freshness, up to 10
    fresh = 0
    if job.posted:
        try:
            age = (datetime.now(timezone.utc).date() - datetime.fromisoformat(job.posted).date()).days
            fresh = 10 if age <= 7 else 6 if age <= 21 else 3 if age <= 45 else 0
        except ValueError:
            pass

    # A posting with no role match at all is rarely a fit, whatever else it has.
    total = role_pts + skill_pts + loc_pts + fresh if role_pts else (skill_pts + loc_pts) * 0.5
    job.score = int(round(min(total, 100)))
    job.reasons = reasons
    job.resume = next((r["resume"] for r in profile.get("resume_for", []) if contains(title, r["phrase"])), "")
    return job.score >= profile.get("min_score", 0)


# ---------------------------------------------------------------- main

def main() -> int:
    profile = yaml.safe_load((ROOT / "profile.yml").read_text())
    sources = yaml.safe_load((ROOT / "sources.yml").read_text())

    started = time.time()
    print("Fetching…")
    jobs, failures = fetch_all(sources)
    print(f"Fetched {len(jobs)} postings in {time.time() - started:.0f}s")

    kept, seen = [], set()
    for job in jobs:
        key = (job.company.lower().strip(), re.sub(r"\W+", " ", job.title.lower()).strip(), "|".join(sorted(job.locations)).lower())
        if not job.url or key in seen:
            continue
        seen.add(key)
        if score_job(job, profile):
            kept.append(job)

    kept.sort(key=lambda j: j.posted or "", reverse=True)  # newest first…
    kept.sort(key=lambda j: -j.score)  # …within each score (stable sort)
    out = []
    for j in kept:
        d = asdict(j)
        d.pop("description")  # keep the page light
        out.append(d)

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({
        "updated": datetime.now(timezone.utc).isoformat(timespec="minutes"),
        "scanned": len(jobs),
        "failed_sources": failures,
        "jobs": out,
    }, indent=1))
    print(f"Wrote {len(out)} matching jobs to {OUT.relative_to(ROOT)}")
    if failures:
        print("Sources that failed:", ", ".join(failures))
    return 0 if jobs else 1


if __name__ == "__main__":
    sys.exit(main())
