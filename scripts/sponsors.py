"""H-1B sponsor lookup built from the U.S. Department of Labor's LCA disclosure data.

Build or refresh the index (run monthly by .github/workflows/update-sponsors.yml):
    python scripts/sponsors.py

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
from datetime import date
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

def candidate_urls(fy: int, q: int) -> list[str]:
    base = "https://www.dol.gov/sites/dolgov/files/ETA/oflc/pdfs"
    f = f"LCA_Disclosure_Data_FY{fy}_Q{q}.xlsx"
    return [f"{base}/FY{fy % 100}Q{q}/{f}", f"{base}/{f}"]


def download_latest(max_files: int = 4) -> list[tuple[str, bytes]]:
    import requests

    headers = {"User-Agent": "Mozilla/5.0 (compatible; job-match/1.0)"}
    today = date.today()
    fy = today.year + (1 if today.month >= 10 else 0)
    found = []
    for year in (fy, fy - 1, fy - 2):
        for q in (4, 3, 2, 1):
            for url in candidate_urls(year, q):
                try:
                    r = requests.get(url, headers=headers, timeout=300)
                except requests.RequestException as exc:
                    print(f"  skip  {url}: {exc}")
                    continue
                if r.ok and r.content[:2] == b"PK":
                    print(f"  ok    {url} ({len(r.content) / 1e6:.0f} MB)")
                    found.append((f"FY{year} Q{q}", r.content))
                    break
            if len(found) >= max_files:
                return found
    return found


def build() -> int:
    from python_calamine import CalamineWorkbook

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
    sys.exit(build())
