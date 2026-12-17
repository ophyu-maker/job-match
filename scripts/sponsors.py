"""H-1B sponsor lookup built from the U.S. Department of Labor's LCA disclosure data.

Build or refresh the index:
    python scripts/sponsors.py                         # try downloading from dol.gov
    python scripts/sponsors.py LCA_Disclosure_Data_FY2026_Q4.xlsx ...   # files downloaded by hand

dol.gov refuses requests from GitHub's servers, so the files usually have to be downloaded by hand from
https://www.dol.gov/agencies/eta/foreign-labor/performance (LCA Program, Disclosure Data).

It downloads the latest quarterly LCA disclosure files from dol.gov, keeps certified H-1B
applications, and writes data/h1b_sponsors.json: {normalized employer name: [name as filed, count]}.
"""

from __future__ import annotations

import bisect
import io
import json
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INDEX = ROOT / "data" / "h1b_sponsors.json"
SUFFIXES = {"inc", "incorporated", "llc", "l l c", "corp", "corporation", "co", "company", "ltd", "limited",
            "lp", "llp", "plc", "pllc", "pc", "na", "the", "usa", "us", "america", "holdings", "group"}
GENERIC = {"global", "american", "united", "first", "national", "data", "tech", "digital", "smart", "general",
           "advanced", "applied", "international", "systems", "solutions", "services", "consulting"}


def normalize(name: str) -> str:
    n = name.lower().split(" dba ")[0].split(" d/b/a ")[0]
    n = n.replace("&", " and ")
    n = re.sub(r"[^a-z0-9 ]+", " ", n)
    words = n.split()
    while words and words[-1] in SUFFIXES:
        words.pop()
    while words and words[0] == "the":
        words.pop(0)
    return " ".join(words)


class SponsorIndex:
    def __init__(self, employers: dict[str, list], period: str):
        self.employers = employers
        self.period = period
        self.keys = sorted(employers)

    @classmethod
    def load(cls, path: Path) -> "SponsorIndex":
        if not path.exists():
            print(f"  note  no sponsor index at {path.name}; SPONSORS flags will rely on postings only")
            return cls({}, "")
        data = json.loads(path.read_text())
        return cls(data["employers"], data.get("period", ""))

    def lookup(self, company: str) -> dict | None:
        """Exact normalized match, else the biggest filer whose name starts with this company's name."""
        n = normalize(company)
        if not n:
            return None
        hit = self.employers.get(n)
        if not hit:
            words = n.split()
            if len(words) == 1 and (len(n) < 4 or n in GENERIC):
                return None
            i = bisect.bisect_left(self.keys, n + " ")
            best = None
            while i < len(self.keys) and self.keys[i].startswith(n + " "):
                cand = self.employers[self.keys[i]]
                if best is None or cand[1] > best[1]:
                    best = cand
                i += 1
            hit = best
        return {"name": hit[0], "count": hit[1], "period": self.period} if hit else None


# ---------------------------------------------------------------- building

PERFORMANCE_PAGE = "https://www.dol.gov/agencies/eta/foreign-labor/performance"
LINK = re.compile(r'href="([^"]*LCA_Disclosure_Data_FY(\d{4})_Q(\d)[^"]*\.xlsx)"', re.I)


def download_latest(max_files: int = 4) -> list[tuple[str, bytes]]:
    """Find the newest LCA disclosure files linked from DOL's OFLC performance page and download them."""
    import requests

    headers = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131 Safari/537.36"}
    page = requests.get(PERFORMANCE_PAGE, headers=headers, timeout=60)
    print(f"  page  {PERFORMANCE_PAGE}: HTTP {page.status_code}")
    page.raise_for_status()
    links = {}
    for href, fy, q in LINK.findall(page.text):
        url = href if href.startswith("http") else "https://www.dol.gov" + href
        links.setdefault((int(fy), int(q)), url)
    print(f"  found {len(links)} LCA disclosure files: {sorted(links)[-6:]}")
    found = []
    for (fy, q) in sorted(links, reverse=True)[:max_files]:
        url = links[(fy, q)]
        r = requests.get(url, headers=headers, timeout=600)
        print(f"  get   {url}: HTTP {r.status_code}, {len(r.content) / 1e6:.0f} MB")
        if r.ok and r.content[:2] == b"PK":
            found.append((f"FY{fy} Q{q}", r.content))
    return found


def build(paths: list[str]) -> int:
    from python_calamine import CalamineWorkbook

    if paths:  # files downloaded by hand from DOL (dol.gov blocks GitHub's servers)
        files = []
        for p in paths:
            m = re.search(r"FY(\d{4})_Q(\d)", p)
            files.append((f"FY{m.group(1)} Q{m.group(2)}" if m else Path(p).stem, Path(p).read_bytes()))
    else:
        files = download_latest()
    if not files:
        print("No LCA disclosure files found; keeping the existing index.")
        return 1
    counts, display = Counter(), {}
    for label, blob in files:
        sheet = CalamineWorkbook.from_filelike(io.BytesIO(blob)).get_sheet_by_index(0).to_python()
        head = [str(h).strip().upper() for h in sheet[0]]
        i_status, i_visa, i_emp = head.index("CASE_STATUS"), head.index("VISA_CLASS"), head.index("EMPLOYER_NAME")
        n_rows = 0
        for row in sheet[1:]:
            if str(row[i_visa]).strip().upper() != "H-1B" or not str(row[i_status]).upper().startswith("CERTIFIED"):
                continue
            raw = str(row[i_emp]).strip()
            key = normalize(raw)
            if key:
                counts[key] += 1
                display.setdefault(key, Counter())[raw] += 1
                n_rows += 1
        print(f"  read  {label}: {n_rows:,} certified H-1B applications")
    labels = [l for l, _ in files]
    period = f"{labels[-1]} to {labels[0]}" if len(labels) > 1 else labels[0]
    employers = {k: [display[k].most_common(1)[0][0], c] for k, c in counts.items()}
    INDEX.parent.mkdir(parents=True, exist_ok=True)
    INDEX.write_text(json.dumps({"source": "U.S. Department of Labor, OFLC LCA disclosure data (certified H-1B)",
                                 "period": period, "employers": employers}, separators=(",", ":")))
    print(f"Wrote {len(employers):,} employers ({period}) to {INDEX.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(build(sys.argv[1:]))
