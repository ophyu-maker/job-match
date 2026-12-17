"""Fetch job postings from public feeds, apply the eligibility rules and score each one against
profile.yml, then write docs/jobs.json for the dashboard.

Run from the repository root:  python scripts/fetch_jobs.py
"""

from __future__ import annotations

import html
import json
import re
import sys
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import requests
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sponsors import SponsorIndex  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "jobs.json"
HEADERS = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131 Safari/537.36",
           "Accept": "application/json", "Accept-Language": "en-US"}
TIMEOUT = 30
TODAY = datetime.now(timezone.utc).date()
MAX_AGE_UNCONFIRMED = 30  # days, for postings from non-official lists


@dataclass
class Job:
    title: str
    company: str
    url: str
    locations: list[str]
    source: str
    official: bool = True  # came straight from the employer's own board (so it is live)
    type: str = "Full-time"
    posted: str | None = None  # ISO date
    description: str = ""
    terms: list[str] = field(default_factory=list)
    sponsorship_note: str = ""  # third-party list's note, used only to exclude
    work_mode: str = ""
    salary: str = ""
    cap_exempt_hint: bool = False
    # filled in by evaluate()
    score: int = 0
    group: str = "other"
    flag: str = "UNKNOWN"
    flag_detail: str = ""
    flag_rank: int = 4
    enrollment_check: str = ""
    timing: str = ""
    level: str = ""
    met: list[str] = field(default_factory=list)
    gaps: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    resume: str = ""
    opt_ok: bool = False


# ================================================================ fetching

def get_json(url: str, **params):
    r = requests.get(url, params=params or None, headers=HEADERS, timeout=TIMEOUT)
    r.raise_for_status()
    return r.json()


def strip_html(text: str) -> str:
    text = html.unescape(text or "")
    text = re.sub(r"<(br|/p|/li|/h\d|/div)[^>]*>", "\n", text, flags=re.I)
    text = re.sub(r"<li[^>]*>", "\n• ", text, flags=re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    return re.sub(r"[ \t\r\f\v]+", " ", re.sub(r"\n\s*\n+", "\n", text)).strip()


def iso_from_epoch(seconds) -> str | None:
    try:
        return datetime.fromtimestamp(float(seconds), tz=timezone.utc).date().isoformat()
    except (TypeError, ValueError, OSError):
        return None


def iso_from_text(value) -> str | None:
    return value[:10] if isinstance(value, str) and re.match(r"\d{4}-\d\d-\d\d", value) else None


def iso_from_workday(text: str | None) -> str | None:
    """'Posted Today', 'Posted Yesterday', 'Posted 3 Days Ago', 'Posted 30+ Days Ago'."""
    if not text:
        return None
    t = text.lower()
    if "today" in t:
        return TODAY.isoformat()
    if "yesterday" in t:
        return (TODAY - timedelta(days=1)).isoformat()
    m = re.search(r"(\d+)\+?\s*day", t)
    return (TODAY - timedelta(days=int(m.group(1)))).isoformat() if m else None


def entry(e, key="board"):
    return e if isinstance(e, dict) else {key: e, "name": str(e).capitalize()}


def fetch_simplify(src: dict) -> list[Job]:
    jobs = []
    for x in get_json(src["url"]):
        if not x.get("active") or not x.get("is_visible", True):
            continue
        jobs.append(Job(
            title=x.get("title", ""), company=x.get("company_name", ""), url=x.get("url", ""),
            locations=x.get("locations") or [], source="Simplify list", official=False,
            type=src.get("type", "Full-time"), posted=iso_from_epoch(x.get("date_posted")),
            terms=x.get("terms") or [], sponsorship_note=x.get("sponsorship") or "",
        ))
    return jobs


def fetch_greenhouse(src: dict) -> list[Job]:
    data = get_json(f"https://boards-api.greenhouse.io/v1/boards/{src['board']}/jobs", content="true")
    return [Job(
        title=x.get("title", ""), company=src["name"], url=x.get("absolute_url", ""),
        locations=[(x.get("location") or {}).get("name", "")], source="Greenhouse",
        posted=iso_from_text(x.get("first_published") or x.get("updated_at")),
        description=strip_html(x.get("content", "")),
    ) for x in data.get("jobs", [])]


def fetch_lever(src: dict) -> list[Job]:
    jobs = []
    for x in get_json(f"https://api.lever.co/v0/postings/{src['board']}", mode="json"):
        cats = x.get("categories") or {}
        locs = cats.get("allLocations") or [cats.get("location", "")]
        sal = x.get("salaryRange") or {}
        jobs.append(Job(
            title=x.get("text", ""), company=src["name"], url=x.get("hostedUrl", ""),
            locations=[l for l in locs if l], source="Lever", type=cats.get("commitment") or "Full-time",
            posted=iso_from_epoch((x.get("createdAt") or 0) / 1000),
            description="\n".join([x.get("descriptionPlain", "")] + [
                f"{l.get('text', '')}\n{strip_html(l.get('content', ''))}" for l in x.get("lists", [])]
                + [x.get("additionalPlain", "")]),
            work_mode={"onsite": "On-site", "hybrid": "Hybrid", "remote": "Remote"}.get(x.get("workplaceType") or "", ""),
            salary=f"${sal['min']:,}–${sal['max']:,} {sal.get('interval', '')}".strip()
            if sal.get("min") and sal.get("max") else "",
        ))
    return jobs


def fetch_ashby(src: dict) -> list[Job]:
    data = get_json(f"https://api.ashbyhq.com/posting-api/job-board/{src['board']}", includeCompensation="true")
    jobs = []
    for x in data.get("jobs", []):
        if x.get("isListed") is False:
            continue
        locs = [x.get("location", "")] + [s.get("location", "") for s in x.get("secondaryLocations") or []]
        comp = (x.get("compensation") or {}).get("compensationTierSummary") or ""
        jobs.append(Job(
            title=x.get("title", ""), company=src["name"], url=x.get("jobUrl", ""),
            locations=[l for l in locs if l] + (["Remote"] if x.get("isRemote") else []), source="Ashby",
            type=x.get("employmentType") or "Full-time", posted=iso_from_text(x.get("publishedAt")),
            description=x.get("descriptionPlain") or strip_html(x.get("descriptionHtml", "")),
            work_mode={"OnSite": "On-site", "Hybrid": "Hybrid", "Remote": "Remote"}.get(x.get("workplaceType") or "", ""),
            salary=comp,
        ))
    return jobs


WORKDAY_DEADLINE = time.time() + 12 * 60  # Workday is slow; never let it hold up the run past this


class OutOfTime(Exception):
    pass


def polite(method: str, url: str, **kw) -> requests.Response:
    """Workday rate-limits bursts (HTTP 429): pause between calls and back off briefly on 429."""
    for wait in (0, 5, 15):
        if time.time() > WORKDAY_DEADLINE:
            raise OutOfTime("Workday time budget used up")
        time.sleep(wait or 0.5)
        r = requests.request(method, url, headers=HEADERS, timeout=TIMEOUT, **kw)
        if r.status_code != 429:
            r.raise_for_status()
            return r
    r.raise_for_status()
    return r


def fetch_workday(src: dict, terms: list[str], wanted) -> list[Job]:
    base = f"https://{src['tenant']}.{src['wd']}.myworkdayjobs.com"
    api = f"{base}/wday/cxs/{src['tenant']}/{src['site']}"
    seen, postings = set(), []
    for term in terms:
        for offset in (0, 20):
            r = polite("POST", f"{api}/jobs", json={"appliedFacets": {}, "limit": 20, "offset": offset, "searchText": term})
            page = r.json().get("jobPostings", [])
            for p in page:
                path = p.get("externalPath")
                if path and path not in seen and wanted(p.get("title", "")):
                    seen.add(path)
                    postings.append(p)
            if len(page) < 20:
                break
    jobs = []
    for p in postings[:25]:
        try:
            info = polite("GET", api + p["externalPath"]).json().get("jobPostingInfo", {})
        except (requests.RequestException, ValueError, OutOfTime):
            info = {}
        locs = [info.get("location") or p.get("locationsText", "")] + (info.get("additionalLocations") or [])
        jobs.append(Job(
            title=p.get("title", ""), company=src["name"],
            url=info.get("externalUrl") or f"{base}/en-US/{src['site']}{p['externalPath']}",
            locations=[l for l in locs if l], source="Workday",
            type=info.get("timeType") or "Full-time",
            posted=iso_from_text(info.get("startDate")) or iso_from_workday(p.get("postedOn")),
            description=strip_html(info.get("jobDescription", "")),
            cap_exempt_hint=bool(src.get("cap_exempt")),
        ))
    return jobs


def fetch_peopleadmin(src: dict, terms: list[str], wanted) -> list[Job]:
    ns = {"a": "http://www.w3.org/2005/Atom"}
    jobs, seen = [], set()
    for term in terms:
        r = requests.get(f"{src['url'].rstrip('/')}/postings/search.atom", params={"query": term},
                         headers=HEADERS, timeout=TIMEOUT)
        r.raise_for_status()
        for e in ET.fromstring(r.content).findall("a:entry", ns):
            title = (e.findtext("a:title", "", ns) or "").strip()
            link_el = e.find("a:link", ns)
            link = link_el.get("href") if link_el is not None else ""
            if not link or link in seen or not wanted(title):
                continue
            seen.add(link)
            content = strip_html(e.findtext("a:content", "", ns) or e.findtext("a:summary", "", ns))
            jobs.append(Job(
                title=title, company=src["name"], url=link, locations=["Washington, DC"], source="PeopleAdmin",
                posted=iso_from_text(e.findtext("a:published", "", ns) or e.findtext("a:updated", "", ns)),
                description=content,
            ))
    return jobs


def fetch_remotive(term: str) -> list[Job]:
    data = get_json("https://remotive.com/api/remote-jobs", search=term, limit=100)
    return [Job(
        title=x.get("title", ""), company=x.get("company_name", ""), url=x.get("url", ""),
        locations=[f"Remote ({x.get('candidate_required_location') or 'anywhere'})"], source="Remotive",
        type=(x.get("job_type") or "full_time").replace("_", "-").capitalize(),
        posted=iso_from_text(x.get("publication_date")), description=strip_html(x.get("description", "")),
        work_mode="Remote", salary=x.get("salary") or "",
    ) for x in data.get("jobs", [])]


def fetch_all(sources: dict, wanted) -> tuple[list[Job], list[str]]:
    terms = sources.get("workday_search", ["machine learning"])
    tasks = (
        [(f"simplify {e.get('type')}", fetch_simplify, (e,)) for e in sources.get("simplify", [])]
        + [(f"greenhouse:{entry(b)['board']}", fetch_greenhouse, (entry(b),)) for b in sources.get("greenhouse", [])]
        + [(f"lever:{entry(b)['board']}", fetch_lever, (entry(b),)) for b in sources.get("lever", [])]
        + [(f"ashby:{entry(b)['board']}", fetch_ashby, (entry(b),)) for b in sources.get("ashby", [])]
        + [(f"workday:{w['tenant']}", fetch_workday, (w, terms, wanted)) for w in sources.get("workday", [])]
        + [(f"peopleadmin:{p['name']}", fetch_peopleadmin, (p, terms, wanted)) for p in sources.get("peopleadmin", [])]
        + [(f"remotive:{t}", fetch_remotive, (t,)) for t in sources.get("remotive_search", [])]
    )

    def run(task):
        name, fn, args = task
        try:
            jobs = fn(*args)
            print(f"  ok    {name}: {len(jobs)} postings")
            return jobs, None
        except Exception as exc:  # one broken feed must not stop the rest
            print(f"  FAIL  {name}: {exc}")
            return [], f"{name}: {exc.__class__.__name__}"

    jobs, failures = [], []
    slow = [t for t in tasks if t[1] is fetch_workday]
    fast = [t for t in tasks if t[1] is not fetch_workday]
    with ThreadPoolExecutor(max_workers=10) as pool, ThreadPoolExecutor(max_workers=3) as wd_pool:
        futures = [pool.submit(run, t) for t in fast] + [wd_pool.submit(run, t) for t in slow]
        for f in futures:
            found, err = f.result()
            jobs.extend(found)
            if err:
                failures.append(err)
    return jobs, failures


# ================================================================ location

US_STATES = set(
    "AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY "
    "NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY DC".split()
)
US_WORDS = ("united states", "usa", "u.s.", " us", "remote in us", "nationwide")
US_CITIES = ("washington", "new york", "san francisco", "seattle", "boston", "austin", "chicago", "virginia",
             "maryland", "california", "texas", "los angeles", "denver", "atlanta", "palo alto", "mountain view")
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


# ================================================================ eligibility rules

def rx(*parts: str) -> re.Pattern:
    return re.compile("|".join(parts), re.I)


# Rule 1: citizenship, permanent residency or clearance -> excluded for every posting.
CITIZEN_ONLY = rx(
    r"u\.?s\.? citizenship (is |will be )?(required|mandatory)", r"must be (a )?u\.?s\.? citizens?",
    r"u\.?s\.? citizens? only", r"only u\.?s\.? citizens", r"requires? u\.?s\.? citizenship",
    r"citizens? or (lawful )?permanent residents?", r"green card holders?", r"permanent residency (is )?required",
    r"security clearance", r"clearance (is )?required", r"active (secret|ts|top secret)", r"ts/sci",
    r"(secret|top secret) clearance", r"(ability|able|eligib\w*) to obtain (and maintain )?(a |an )?(security |government )?clearance",
    r"clearance eligib", r"must be (able to be )?(clearable|cleared)", r"dod clearance", r"polygraph",
)
# Rule 2: full-time postings that rule out sponsorship.
NO_SPONSOR = rx(
    r"(will|do|does|can|are) not (be able to )?(provide |offer |consider )?(visa |immigration |h-?1b )?sponsor",
    r"unable to (provide |offer )?(visa |immigration |h-?1b )?sponsor", r"cannot (provide |offer )?(visa |h-?1b )?sponsor",
    r"no (visa |h-?1b |immigration )?sponsorship", r"(visa |h-?1b )?sponsorship (is |will )?(not|n't) (be )?(available|provided|offered)",
    r"not (be )?eligible for (visa |h-?1b )?sponsorship", r"not in a position to sponsor",
    r"authori[sz]ed to work[^.]{0,80}without[^.]{0,40}sponsorship", r"without (the need for )?(current or future |now or future )?(visa |employer )?sponsorship",
    r"not (provide|offer) (visa |h-?1b )?sponsorship",
)
# Rule 3: internships that explicitly exclude F-1 / CPT / OPT students.
NO_F1 = rx(
    r"(cpt|opt|f-?1)[^.]{0,60}(not (be )?(eligible|accepted|considered|permitted|supported)|ineligible)",
    r"not (eligible|accept\w*|consider\w*|support\w*)[^.]{0,40}\b(cpt|opt|f-?1)\b",
    r"\b(no|without) (cpt|opt)\b",
)
# Statements that rule out OPT/STEM OPT workers too (they need sponsorship "in the future").
NO_FUTURE_SPONSOR = rx(
    r"now or in the future", r"currently or in the future", r"at any time in the future",
    r"authori[sz]ed to work[^.]{0,80}without[^.]{0,40}sponsorship", r"without (the need for )?(current or future |now or future )?(visa |employer )?sponsorship",
    r"permanent(ly)? (work )?authori[sz]", r"unrestricted (work )?authori[sz]", r"not (eligible|accept\w*|consider\w*)[^.]{0,40}\b(opt|stem opt|ead)\b",
    r"\b(opt|stem opt|ead)\b[^.]{0,40}not (be )?(eligible|accepted|considered)",
)
# Postings that say OPT / STEM OPT / F-1 candidates are welcome.
OPT_YES = rx(
    r"\b(stem[- ]opt|opt|cpt|f-?1)\b[^.]{0,50}\b(welcome|accepted|eligible|encouraged|considered|supported)",
    r"(welcome|accept\w*|consider\w*|support\w*|open to)[^.]{0,40}\b(stem[- ]opt|opt|cpt|f-?1)\b",
    r"e-?verify[^.]{0,60}stem opt|stem opt[^.]{0,60}e-?verify",
)
SPONSOR_YES = rx(
    r"(will|can|does|do|is able to|are able to) (provide |offer )?(visa |h-?1b |immigration )?sponsor(ship)?\b(?! is not)",
    r"(visa |h-?1b )?sponsorship (is )?(available|provided|offered)", r"we sponsor (visas|h-?1b)",
)
EVERIFY = re.compile(r"e-?verify", re.I)
CAP_EXEMPT_TEXT = re.compile(r"cap[- ]exempt", re.I)
UNIVERSITY = re.compile(r"\b(university|college|institute of technology|polytechnic)\b", re.I)

# Enrollment requirements that clash with graduating in May 2027.
ENROLLMENT = rx(
    r"returning to (school|university|campus|your studies)", r"return(ing)? to (an? )?(academic|degree) program",
    r"must be (currently )?enrolled[^.]{0,80}(after|following|upon completion|through|fall|following the internship)",
    r"continu(e|ing) (your |their )?(studies|education|enrollment)[^.]{0,40}after the internship",
    r"graduat\w+ (date )?(between|in|of|no earlier than|after) [^.]{0,30}(dec(ember)? 2027|2028|2029)",
    r"(expected )?graduation[^.]{0,30}(fall 2027|winter 2027|spring 2028|2028|2029)",
    r"at least one (more )?(semester|quarter|term) (remaining|left|of school)",
)
ENTRY_WORDS = re.compile(
    r"\b(intern|internship|co-?op|new grad|graduate|entry[- ]level|early career|junior|jr\.?|associate|"
    r"university|campus|apprentice|fellow(ship)?|i)\b", re.I)
YEARS = re.compile(
    r"(\d{1,2})\s*(?:\+|plus)?\s*(?:-|–|to)?\s*(?:\d{1,2})?\s*\+?\s*years?(?:'|’)?\s+(?:of\s+)?"
    r"(?:[a-z/&,-]+\s+){0,6}?(?:experience|exp\b)", re.I)
SALARY = re.compile(
    r"\$\s?\d{2,3}(?:,\d{3})+(?:\.\d+)?\s*(?:-|–|—|to)\s*\$?\s?\d{2,3}(?:,\d{3})+(?:\.\d+)?(?:\s*(?:USD|per year|/year|annually))?"
    r"|\$\s?\d{2,3}(?:\.\d\d)?\s*(?:-|–|—|to)\s*\$?\s?\d{2,3}(?:\.\d\d)?\s*(?:/\s?hr|/\s?hour|per hour|hourly)"
    r"|\$\s?\d{2,3}(?:\.\d\d)?\s*(?:/\s?hr|/\s?hour|per hour)", re.I)
REQUIRED_HEAD = re.compile(
    r"(minimum|basic|required|requirements|qualifications|what you('|’)ll need|what we('|’)re looking for|"
    r"you (will )?have|who you are|you bring|must have)", re.I)
PREFERRED_HEAD = re.compile(
    r"(preferred|nice to have|bonus|plus(es)?\b|desired|ideal(ly)?|what (we|you)('|’)ll offer|benefits|"
    r"compensation|about (us|the company)|pay (range|transparency)|equal (employment )?opportunity)", re.I)

# Technical and professional requirements we look for in the required-qualifications text.
# Labels found that match a profile skill are "met", others are "gaps".
VOCAB = {
    "python": r"\bpython\b", "sql": r"\bsql\b", "r": r"\bR\b(?![&/])", "java": r"\bjava\b(?!script)",
    "c++": r"c\+\+", "c#": r"\bc#", "go": r"\bgolang\b|\bgo\b(?= (?:or|and|,))", "rust": r"\brust\b",
    "scala": r"\bscala\b", "javascript": r"javascript|\bnode\.?js\b", "typescript": r"typescript",
    "react": r"\breact\b", "pandas": r"\bpandas\b", "numpy": r"\bnumpy\b",
    "pytorch": r"pytorch", "tensorflow": r"tensorflow", "jax": r"\bjax\b", "scikit-learn": r"scikit|sklearn",
    "machine learning": r"machine learning|\bml\b", "deep learning": r"deep learning|neural net",
    "nlp": r"\bnlp\b|natural language", "computer vision": r"computer vision",
    "llm": r"\bllms?\b|large language model", "generative ai": r"generative ai|\bgenai\b|gen ai",
    "rag": r"\brag\b|retrieval[- ]augmented", "ai agents": r"\bai agents?\b|agentic",
    "prompt engineering": r"prompt engineering|prompting", "evaluation": r"\bevals?\b|evaluation",
    "fine-tuning": r"fine[- ]tun", "reinforcement learning": r"reinforcement learning|\brlhf\b",
    "statistics": r"statistic", "data analysis": r"data analy", "data visualization": r"visuali[sz]ation|tableau|power bi",
    "spark": r"\bspark\b|pyspark", "airflow": r"airflow", "kafka": r"kafka", "dbt": r"\bdbt\b",
    "aws": r"\baws\b|amazon web services", "gcp": r"\bgcp\b|google cloud", "azure": r"\bazure\b",
    "docker": r"docker|containeri", "kubernetes": r"kubernetes|\bk8s\b", "mlops": r"mlops|model deployment",
    "rest api": r"\brest(ful)?\b|\bapis?\b", "fastapi": r"fastapi", "git": r"\bgit\b|github",
    "testing": r"\btesting\b|unit tests?|\bqa\b", "hugging face": r"hugging ?face", "transformers": r"transformers\b",
    "sap": r"\bsap\b", "oracle": r"\boracle\b", "erp": r"\berp\b", "excel": r"\bexcel\b",
    "stakeholder management": r"stakeholder|client[- ]facing|customer[- ]facing",
    "requirements gathering": r"requirements gathering|business requirements",
    "project management": r"project management", "technical support": r"technical support|troubleshoot",
    "bachelor's": r"bachelor|\bb\.s\.|\bbs\b|undergraduate degree",
    "master's": r"master'?s|\bm\.s\.|\bms\b", "phd": r"\bph\.?d\b|doctorate",
}
VOCAB = {k: re.compile(v, 0 if k == "r" else re.I) for k, v in VOCAB.items()}
SKILL_ALIASES = {"neural networks": "deep learning", "graph neural networks": "deep learning",
                 "openai api": "llm", "anthropic api": "llm", "sqlite": "sql"}


def contains(text: str, phrase: str) -> bool:
    return phrase.lower() in text


def years_required(desc: str) -> int | None:
    found = [int(m.group(1)) for m in YEARS.finditer(desc or "")]
    found = [n for n in found if 0 < n <= 15]
    return min(found) if found else None


def required_section(desc: str) -> str:
    """The text between a 'requirements' heading and the next 'preferred'/benefits heading."""
    out, inside = [], False
    for line in (desc or "").split("\n"):
        short = len(line) < 90
        if short and PREFERRED_HEAD.search(line):
            inside = False
            continue
        if short and REQUIRED_HEAD.search(line):
            inside = True
            continue
        if inside:
            out.append(line)
    return "\n".join(out) if out else (desc or "")  # no headings found: use the whole description


def qualifications(desc: str, skills: set[str]) -> tuple[list[str], list[str]]:
    req = required_section(desc)
    found = [k for k, pat in VOCAB.items() if pat.search(req)]
    have = skills | {SKILL_ALIASES[s] for s in skills if s in SKILL_ALIASES}
    met = [k for k in found if k in have]
    gaps = []
    for k in found:
        if k in have:
            continue
        # "PyTorch or TensorFlow": an alternative to something I have is not a gap
        lines = [l for l in req.split("\n") if VOCAB[k].search(l)]
        if lines and all(re.search(r"\bor\b|/", l) and any(VOCAB[m].search(l) for m in met) for l in lines):
            continue
        gaps.append(k)
    return met, gaps


def term_timing(job: Job, graduation: str) -> str:
    """Flag internships that run after graduation (post-completion OPT, not CPT)."""
    if job.type != "Internship":
        return ""
    if any(re.search(r"(summer|fall|winter) 2027|2028", t, re.I) for t in job.terms) \
            or re.search(r"summer 2027|fall 2027", job.title, re.I):
        return f"Runs after your {graduation[:4]} graduation: check it accepts post-completion OPT, not CPT"
    return ""


def evaluate(job: Job, profile: dict, sponsors: SponsorIndex) -> bool:
    """Apply the rules and fill in score, flags and notes. Return False to drop the job."""
    title = f" {job.title.lower()} "
    desc = job.description or ""
    blob = f"{job.title}\n{desc}"

    # ---- basic filters
    if any(contains(title, w) for w in profile.get("exclude_title", [])):
        return False
    if any(n.lower() in job.company.lower() for n in profile.get("never_show", [])):
        return False
    if profile.get("us_only") and not location_ok(job):
        return False
    if job.type == "Internship" or "intern" in job.type.lower() or re.search(r"\bintern(ship)?\b|co-?op", title):
        job.type = "Internship"
        allowed = set(profile.get("internship_terms", []))
        if job.terms and allowed and not allowed.intersection(job.terms):
            return False
    elif job.type == "New grad" or job.type.lower().replace("_", " ").replace("-", " ") in (
            "full time", "fulltime", "regular", "permanent"):
        job.type = "Full-time"
    squash = lambda t: re.sub(r"[\s_-]+", "", t.lower())  # "Part-time", "PartTime", "part_time" alike
    if any(squash(t) in squash(job.type) for t in profile.get("exclude_types", [])):
        return False
    if not job.official and job.posted and (TODAY - date.fromisoformat(job.posted)).days > MAX_AGE_UNCONFIRMED:
        return False

    role = max(profile["target_roles"], key=lambda r: r["weight"] if contains(title, r["phrase"]) else -1)
    if not contains(title, role["phrase"]):
        return False  # only target roles

    # ---- sponsorship and visa rules
    note = job.sponsorship_note.lower()
    if CITIZEN_ONLY.search(blob) or "citizenship is required" in note:
        return False
    is_intern = job.type == "Internship"
    says_no_sponsor = bool(NO_SPONSOR.search(desc)) or note == "does not offer sponsorship"
    rules_out_opt = bool(NO_FUTURE_SPONSOR.search(desc))
    opt_ok = bool(OPT_YES.search(desc)) and not rules_out_opt
    if is_intern:
        if NO_F1.search(desc):
            return False
    elif rules_out_opt:
        return False  # "authorized without sponsorship now or in the future" excludes OPT too
    # A full-time posting that only says it won't sponsor H-1B still accepts OPT / STEM OPT: keep, tag NO-H1B.

    # ---- level
    years = years_required(desc)
    if years is not None and years > profile.get("max_years_required", 99):
        return False
    mid = years is not None and years >= profile.get("mid_level_years", 99)
    entry = is_intern or job.source == "Simplify list" or bool(ENTRY_WORDS.search(job.title))
    job.level = "Internship" if is_intern else "Mid-level: check requirements" if mid else (
        "Entry-level" if entry else "Level not stated")

    # ---- flags (official sources only: DOL LCA data and the employer's own posting)
    match = sponsors.lookup(job.company)
    everify = bool(EVERIFY.search(desc))
    sponsor_text = bool(SPONSOR_YES.search(desc)) and not says_no_sponsor
    detail = []
    if CAP_EXEMPT_TEXT.search(desc) or UNIVERSITY.search(job.company) or job.cap_exempt_hint:
        flag = "CAP-EXEMPT"
        detail.append("University or college employer" if UNIVERSITY.search(job.company) else "Posting says cap-exempt")
    elif says_no_sponsor:
        flag = "NO-H1B"
        detail.append("Posting says it won't sponsor H-1B; OPT / STEM OPT work is still possible")
    elif (match or sponsor_text) and everify:
        flag = "SPONSORS + E-VERIFY"
    elif match or sponsor_text:
        flag = "SPONSORS"
    elif everify:
        flag = "E-VERIFY"
    else:
        flag = "UNKNOWN"
    if flag != "NO-H1B":
        if match:
            detail.append(f"DOL LCA data: {match['count']:,} certified H-1B applications as “{match['name']}” ({match['period']})")
        elif sponsor_text:
            detail.append("Posting says it offers visa sponsorship")
        if everify:
            detail.append("Posting mentions E-Verify")
    if opt_ok:
        detail.insert(0, "Posting says OPT / STEM OPT / F-1 candidates are welcome")
    job.opt_ok = opt_ok
    job.flag = flag
    job.flag_rank = ["CAP-EXEMPT", "SPONSORS + E-VERIFY", "SPONSORS", "E-VERIFY", "UNKNOWN", "NO-H1B"].index(flag)
    job.flag_detail = "; ".join(detail)

    # ---- timing and enrollment
    job.timing = term_timing(job, str(profile.get("graduation", "")))
    m = ENROLLMENT.search(desc)
    if m and is_intern:
        snippet = desc[max(0, m.start() - 40):m.end() + 40].strip().replace("\n", " ")
        job.enrollment_check = f"Posting says: “…{snippet}…”"

    # ---- score (0-100)
    skills = {s.lower() for s in profile.get("skills", [])}
    job.met, job.gaps = qualifications(desc, skills) if desc else ([], [])
    role_pts = role["weight"] * 0.9  # up to 45
    if job.met or job.gaps:
        qual_pts = 25 * len(job.met) / (len(job.met) + len(job.gaps))
    else:
        qual_pts = 12  # nothing to check: neutral
        if not desc:
            job.notes.append("Feed has no description: open the posting to check requirements")
    locs = " | ".join(job.locations).lower()
    loc_pts = 10 if any(p in locs for p in profile.get("preferred_locations", [])) else 5
    level_pts = 10 if entry and not mid else 0 if mid else 5
    fresh = 3
    if job.posted:
        age = (TODAY - date.fromisoformat(job.posted)).days
        fresh = 5 if age <= 7 else 3 if age <= 21 else 1
    opt_bonus = 5 if opt_ok else 0
    dream = 5 if any(d.lower() in job.company.lower() for d in profile.get("dream_employers", [])) else 0
    job.score = int(round(min(role_pts + qual_pts + loc_pts + level_pts + fresh + dream + opt_bonus, 100)))

    if years is not None:
        job.notes.append(f"Asks for {years}+ years: your graduate AI/ML projects and enterprise IT years may count")
    if "phd" in job.gaps:
        job.notes.append("Mentions a PhD: check whether it's required or only preferred")

    job.group = role.get("group", "other")
    job.resume = next((r["resume"] for r in profile.get("resume_for", []) if contains(title, r["phrase"])), "")
    if not job.salary:
        s = SALARY.search(desc)
        job.salary = s.group(0).strip() if s else ""
    if not job.work_mode:
        low = (locs + " " + desc[:3000]).lower()
        job.work_mode = "Remote" if "remote" in locs else "Hybrid" if "hybrid" in low else ""
    return job.score > profile.get("min_score", 0)


# ================================================================ main

def main() -> int:
    profile = yaml.safe_load((ROOT / "profile.yml").read_text())
    sources = yaml.safe_load((ROOT / "sources.yml").read_text())
    sponsors = SponsorIndex.load(ROOT / "data" / "h1b_sponsors.json")
    phrases = [r["phrase"] for r in profile["target_roles"]]

    def wanted(title: str) -> bool:
        t = f" {title.lower()} "
        return any(p in t for p in phrases)

    started = time.time()
    print("Fetching…")
    jobs, failures = fetch_all(sources, wanted)
    print(f"Fetched {len(jobs)} postings in {time.time() - started:.0f}s")

    kept, seen = [], set()
    for job in jobs:
        key = (job.company.lower().strip(), re.sub(r"\W+", " ", job.title.lower()).strip(),
               "|".join(sorted(job.locations)).lower())
        if not job.url or key in seen:
            continue
        seen.add(key)
        if evaluate(job, profile, sponsors):
            kept.append(job)

    kept.sort(key=lambda j: j.posted or "", reverse=True)
    kept.sort(key=lambda j: -j.score)
    out = []
    for j in kept:
        d = asdict(j)
        for k in ("description", "sponsorship_note", "cap_exempt_hint", "official"):
            d.pop(k)
        out.append(d)

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({
        "updated": datetime.now(timezone.utc).isoformat(timespec="minutes"),
        "scanned": len(jobs),
        "sponsor_data": sponsors.period,
        "failed_sources": failures,
        "jobs": out,
    }, indent=1, ensure_ascii=False))
    print(f"Wrote {len(out)} matching jobs to {OUT.relative_to(ROOT)}")
    if failures:
        print("Sources that failed:", ", ".join(failures))
    return 0 if jobs else 1


if __name__ == "__main__":
    sys.exit(main())
