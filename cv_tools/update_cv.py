#!/usr/bin/env python3
"""
update_cv.py - Refresh the LaTeX CV in cv/ from INSPIRE-HEP and _talks/.

What it does
  1. Citation counts: every paper entry in cv/pubs.tex (\\rdpaper, \\rdpaperstar,
     \\rdpaperstaropen) and every \\item with an arXiv number in cv/cv_short.tex
     gets its citation count refreshed from INSPIRE (matched by arXiv number).
     Existing formatting (bold or not) is kept. Entries with no count yet get
     one appended after the arXiv number.
  2. Top-cited box: entries in the TOP CITED PUBLICATIONS box are re-sorted by
     citations. The script warns if a small-collaboration paper outside the box
     now beats the weakest paper inside it.
  3. Citation metrics: number of papers, h-index, and total citations, with and
     without the author-count cut, plus the INSPIRE snapshot date.
  4. Iowa group: names listed in cv_tools/config.yml are wrapped in \\iowa{...}
     in author lists of cv/pubs.tex. Warns if such a paper is not starred.
  5. Talks: rebuilds the longtable in cv/talks.tex from _talks/*.md, using the
     filters, labels, and overrides in cv_tools/config.yml.
  6. Report: lists INSPIRE papers (<= max_nauthors) that are not in the CV.

Usage
    python cv_tools/update_cv.py            # update files in place
    python cv_tools/update_cv.py --dry-run  # show what would change

Requirements: requests, PyYAML.
"""

import argparse
import datetime
import difflib
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import requests
import yaml

ROOT = Path(__file__).resolve().parent.parent
CV_DIR = ROOT / "cv"
TALKS_DIR = ROOT / "_talks"
CV_MAIN = "cv_short"  # main .tex file in cv/
PDF_OUT = ROOT / "files" / "academic_CV.pdf"
CONFIG = yaml.safe_load((Path(__file__).parent / "config.yml").read_text())

INSPIRE_API = "https://inspirehep.net/api/literature"
FIELDS = "titles,author_count,citation_count,arxiv_eprints,citeable,control_number"
HEADERS = {"User-Agent": "cv-updater (python-requests)"}
ARXIV_RE = re.compile(r"arXiv:\s*(\d{4}\.\d{4,5})")
PAPER_MACROS = ("rdpaperstaropen", "rdpaperstar", "rdpaper")  # longest first
TODAY = datetime.date.today()

warnings: list[str] = []


def warn(msg: str) -> None:
    warnings.append(msg)


# ---------------------------------------------------------------------------
# INSPIRE
# ---------------------------------------------------------------------------


def inspire_get(query: str, size: int = 1000) -> list[dict]:
    params = {"q": query, "size": size, "fields": FIELDS, "sort": "mostrecent"}
    for attempt in range(4):
        r = requests.get(INSPIRE_API, params=params, headers=HEADERS, timeout=60)
        if r.status_code == 429:
            time.sleep(5 * (attempt + 1))
            continue
        r.raise_for_status()
        return [h["metadata"] for h in r.json()["hits"]["hits"]]
    r.raise_for_status()
    return []


def arxiv_ids(rec: dict) -> list[str]:
    return [e["value"] for e in rec.get("arxiv_eprints", [])]


def fetch_by_arxiv(ids: set[str]) -> dict[str, dict]:
    """Return {arXiv id: record} for papers not in the author profile (e.g. white papers)."""
    out: dict[str, dict] = {}
    ids = sorted(ids)
    for i in range(0, len(ids), 25):
        chunk = ids[i : i + 25]
        for rec in inspire_get(" or ".join(f"arxiv:{a}" for a in chunk), size=len(chunk) * 2):
            for a in arxiv_ids(rec):
                out[a] = rec
    return out


def h_index(counts: list[int]) -> int:
    counts = sorted(counts, reverse=True)
    return sum(1 for i, c in enumerate(counts, start=1) if c >= i)


# ---------------------------------------------------------------------------
# LaTeX helpers
# ---------------------------------------------------------------------------


def mask_comments(tex: str) -> str:
    """Replace commented-out text with spaces so offsets are preserved."""
    out = []
    for line in tex.splitlines(keepends=True):
        m = re.search(r"(?<!\\)%", line)
        if m:
            body = line[: m.start()]
            tail = line[m.start() :]
            line = body + re.sub(r"[^\n]", " ", tail)
        out.append(line)
    return "".join(out)


def brace_group(tex: str, pos: int) -> tuple[int, int]:
    """Given tex[pos:] starting (after whitespace) with '{', return (start, end) of the
    group including braces."""
    while tex[pos].isspace():
        pos += 1
    if tex[pos] != "{":
        raise ValueError(f"expected '{{' at offset {pos}: {tex[pos:pos+40]!r}")
    depth, i = 0, pos
    while i < len(tex):
        c = tex[i]
        if c == "\\":  # skip the escaped character (\{, \}, \\)
            i += 2
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return pos, i + 1
        i += 1
    raise ValueError("unbalanced braces")


def find_papers(tex: str) -> list[dict]:
    """Locate \\rdpaper-type entries outside comments."""
    masked = mask_comments(tex)
    papers = []
    pattern = re.compile(r"\\(" + "|".join(PAPER_MACROS) + r")(?![a-zA-Z])")
    for m in pattern.finditer(masked):
        try:
            t0, t1 = brace_group(masked, m.end())
            a0, a1 = brace_group(masked, t1)
            r0, r1 = brace_group(masked, a1)
        except ValueError as e:
            warn(f"pubs.tex: could not parse entry at offset {m.start()}: {e}")
            continue
        papers.append(
            dict(
                start=m.start(),
                end=r1,
                macro=m.group(1),
                title=tex[t0 + 1 : t1 - 1],
                authors=(a0 + 1, a1 - 1),
                ref=(r0 + 1, r1 - 1),
            )
        )
    return papers


CIT_PATTERNS = [
    # "citations: \textbf{348}" or "citations: 4"
    re.compile(r"(citations?:\s*(?:\\textbf\{)?)(\d[\d,]*)"),
    # "\textbf{105 citations}" or "105 citations"
    re.compile(r"(\\textbf\{)?(\d[\d,]*)(\}?\s*citations?|\s+citations?\}?)"),
]


def set_citations(text: str, n: int, arxiv: str | None) -> str:
    """Update the citation number in a reference string, or append one."""
    for pat in CIT_PATTERNS:
        m = pat.search(text)
        if m:
            return text[: m.start(2)] + f"{n}" + text[m.end(2) :]
    if n == 0 or not arxiv:
        return text
    m = re.search(r"arXiv:\s*" + re.escape(arxiv), text)
    if not m:
        return text
    sep = r"\rdsep " if r"\rdsep" in text else ", "
    word = "citation" if n == 1 else "citations"
    return text[: m.end()] + f"{sep}{n} {word}" + text[m.end() :]


def fix_plural(text: str) -> str:
    return re.sub(r"\b1(\}?)\s+citations\b", r"1\1 citation", text)


def title_words(t: str) -> set[str]:
    t = re.sub(r"\\[a-zA-Z]+|[$^{}_\\]", "", t.lower())
    return set(re.findall(r"[a-z0-9]+", t))


def title_overlap(a: str, b: str) -> float:
    """Jaccard overlap of title words (robust to reordered journal titles)."""
    wa, wb = title_words(a), title_words(b)
    return len(wa & wb) / max(1, len(wa | wb))


def normalize_title(t: str) -> str:
    t = re.sub(r"\\[a-zA-Z]+|[$^{}_\\]", "", t)
    return re.sub(r"[^a-z0-9]", "", t.lower())


# ---------------------------------------------------------------------------
# Publications
# ---------------------------------------------------------------------------


def update_pubs(tex: str, by_arxiv: dict, by_title: dict) -> tuple[str, set[str]]:
    seen: set[str] = set()
    papers = find_papers(tex)
    # Work back to front so offsets stay valid.
    for p in reversed(papers):
        r0, r1 = p["ref"]
        ref = tex[r0:r1]
        m = ARXIV_RE.search(ref)
        rec = None
        arxiv = m.group(1) if m else None
        if arxiv:
            rec = by_arxiv.get(arxiv)
            if rec is not None:
                if title_overlap(p["title"], rec["titles"][0]["title"]) < 0.5:
                    warn(
                        f"pubs.tex: arXiv:{arxiv} is '{rec['titles'][0]['title'][:50]}' on INSPIRE, "
                        f"but the CV title is '{p['title'][:50]}'. Check the arXiv number."
                    )
        if rec is None:
            rec = by_title.get(normalize_title(p["title"]))
            if rec is None:
                warn(f"pubs.tex: no INSPIRE match for '{p['title'][:60]}' (add an arXiv number)")
                continue
            if not arxiv:
                warn(f"pubs.tex: '{p['title'][:60]}' matched by title; consider adding arXiv:{(arxiv_ids(rec) or ['?'])[0]}")
        seen.update(arxiv_ids(rec))
        new_ref = fix_plural(set_citations(ref, rec.get("citation_count", 0), arxiv))
        tex = tex[:r0] + new_ref + tex[r1:]
    return tex, seen


def update_community_items(tex: str, by_arxiv: dict) -> tuple[str, set[str]]:
    """Update 'citations: N' in \\item lines that carry an arXiv number (cv_short.tex)."""
    seen: set[str] = set()
    out = []
    for line in tex.splitlines(keepends=True):
        if line.lstrip().startswith("%") or r"\item" not in line:
            out.append(line)
            continue
        m = ARXIV_RE.search(line)
        if m and m.group(1) in by_arxiv:
            rec = by_arxiv[m.group(1)]
            seen.add(m.group(1))
            line = set_citations(line, rec.get("citation_count", 0), m.group(1))
        elif m:
            warn(f"cv_short.tex: arXiv:{m.group(1)} not found on INSPIRE")
        out.append(line)
    return "".join(out), seen


def sort_top_cited(tex: str, by_arxiv: dict, small_papers: list[dict]) -> str:
    sec = tex.find(r"\section{TOP CITED PUBLICATIONS}")
    if sec < 0:
        return tex
    end = tex.find(r"\end{rdlist}", sec)
    entries = [p for p in find_papers(tex) if sec < p["start"] < end]
    if not entries:
        return tex

    def cites(p):
        # Counts were already refreshed by update_pubs(), so read them from the text.
        ref = tex[p["ref"][0] : p["ref"][1]]
        for pat in CIT_PATTERNS:
            m = pat.search(ref)
            if m:
                return int(m.group(2).replace(",", ""))
        return 0

    texts = [tex[p["start"] : p["end"]] for p in entries]
    counts = [cites(p) for p in entries]
    order = sorted(range(len(entries)), key=lambda i: -counts[i])
    for slot, src in reversed(list(zip(entries, order))):
        tex = tex[: slot["start"]] + texts[src] + tex[slot["end"] :]

    in_box = {m.group(1) for t in texts for m in ARXIV_RE.finditer(t)}
    floor = min(counts)
    for rec in small_papers:
        if not set(arxiv_ids(rec)) & in_box and rec.get("citation_count", 0) > floor:
            warn(
                f"Top-cited box: '{rec['titles'][0]['title'][:60]}' has {rec['citation_count']} "
                f"citations, more than the weakest boxed paper ({floor})."
            )
    return tex


def update_metrics(tex: str, records: list[dict]) -> str:
    cfg = CONFIG["metrics"]
    recs = [r for r in records if r.get("citeable", False) or not cfg.get("only_citeable")]
    small = [r for r in recs if r.get("author_count", 1) <= cfg["max_nauthors"]]
    vals = {
        "Publications": (len(small), len(recs)),
        "h-index": (h_index([r.get("citation_count", 0) for r in small]), h_index([r.get("citation_count", 0) for r in recs])),
        "Total citations": (sum(r.get("citation_count", 0) for r in small), sum(r.get("citation_count", 0) for r in recs)),
    }
    for key, (a, b) in vals.items():
        pat = re.compile(r"(\\textBF\{" + re.escape(key) + r"\}:\s*)[\d,]+(\s*\([^)]*\)\s*/\s*)[\d,]+")
        tex, n = pat.subn(lambda m: f"{m.group(1)}{a:,}{m.group(2)}{b:,}", tex)
        if n == 0:
            warn(f"pubs.tex: metrics line for '{key}' not found")
    stamp = TODAY.strftime("%B %Y")
    tex = re.sub(
        r"\\textbf\{Citation metrics\}(\s*\(INSPIRE-HEP,[^)]*\))?:",
        lambda m: rf"\textbf{{Citation metrics}} (INSPIRE-HEP, {stamp}):",
        tex,
    )
    return tex


def highlight_iowa(tex: str) -> str:
    papers = find_papers(tex)
    pats = []
    for person in CONFIG.get("iowa_group", []):
        for v in person.get("variants", [re.escape(person["name"])]):
            pats.append(re.compile(r"(?<!\\iowa\{)(?<![A-Za-z])(" + v + r")(?![A-Za-z])"))
    for p in reversed(papers):
        a0, a1 = p["authors"]
        authors = tex[a0:a1]
        new = authors
        for pat in pats:
            new = pat.sub(r"\\iowa{\1}", new)
        if r"\iowa{" in new and p["macro"] == "rdpaper":
            warn(f"pubs.tex: '{p['title'][:60]}' has an Iowa group author but is not starred")
        tex = tex[:a0] + new + tex[a1:]
    return tex


def report_missing(records: list[dict], in_cv: set[str]) -> None:
    n = CONFIG["metrics"]["max_nauthors"]
    missing = [r for r in records if r.get("author_count", 1) <= n and arxiv_ids(r) and not set(arxiv_ids(r)) & in_cv]
    if missing:
        print(f"\nINSPIRE papers with <= {n} authors not in the CV ({len(missing)}), for reference:")
        for r in missing:
            print(f"  arXiv:{arxiv_ids(r)[0]:<11} {r.get('citation_count', 0):>4} cit.  {r['titles'][0]['title'][:70]}")


# ---------------------------------------------------------------------------
# Talks
# ---------------------------------------------------------------------------


def read_talk(path: Path) -> dict:
    text = path.read_text(encoding="utf-8")
    m = re.match(r"---\s*\n(.*?)\n---", text, re.S)
    fm: dict = {}
    for line in (m.group(1) if m else "").splitlines():
        k, _, v = line.partition(":")
        fm[k.strip()] = v.strip().strip('"').strip()
    return fm


def parse_mmyyyy(s: str) -> tuple[int, int]:
    mm, yyyy = s.strip().split("/")[-2:]
    return int(yyyy), int(mm)


def tex_escape(s: str) -> str:
    s = s.replace("&amp;", "&").replace("&apos;", "'").replace("&quot;", '"')
    return re.sub(r"(?<!\\)([&%#_])", r"\\\1", s)


def build_talk_rows() -> tuple[list[str], int]:
    cfg = CONFIG["talks"]
    since = parse_mmyyyy(cfg["since"])
    include = {t.lower() for t in cfg["include_types"]}
    files = sorted(TALKS_DIR.glob("*.md"))
    rows = []
    used = set()
    for f in files:
        t = read_talk(f)
        if not t.get("date") or not t.get("venue"):
            continue
        ttype = t.get("type", "").strip().lower()
        ym = parse_mmyyyy(t["date"])
        if ttype not in include or ym < since:
            continue
        venue = re.sub(r"\s+", " ", t["venue"]).strip()
        years = {int(y) for y in re.findall(r"\b(20\d\d)\b", venue)}
        if years and ym[0] not in years:
            warn(f"talks: '{f.name}' is dated {t['date']} but the venue says {sorted(years)}. Check the talk sheet.")
        label = next((v for k, v in cfg["labels"].items() if k.lower() == ttype), ttype.title())
        text = f"{venue}, {t.get('location', '').strip()}".strip(", ")
        skip = False
        for i, o in enumerate(cfg.get("overrides", [])):
            mt = o["match"]
            if mt.get("date") and parse_mmyyyy(mt["date"]) != ym:
                continue
            if mt.get("venue") and mt["venue"].lower() not in venue.lower():
                continue
            if mt.get("title") and mt["title"].lower() not in t.get("title", "").lower():
                continue
            used.add(i)
            skip = o.get("skip", False)
            label = o.get("label", label)
            text = o.get("venue", text)
            if o.get("date"):
                ym = parse_mmyyyy(o["date"])
            break
        if not skip:
            num = int(t.get("talk_number") or 0)
            rows.append((ym, num, label, text))
    for i, o in enumerate(cfg.get("overrides", [])):
        if i not in used:
            warn(f"talks: override {o['match']} matched no talk in _talks/")
    for e in cfg.get("extra", []):
        rows.append((parse_mmyyyy(e["date"]), 10**6, e["label"], e["venue"]))

    rows.sort(key=lambda r: (r[0], r[1]), reverse=True)
    lines = []
    for (y, m), _, label, text in rows:
        when = datetime.date(y, m, 1).strftime("%B %Y")
        upcoming = " (upcoming)" if cfg.get("mark_upcoming") and (y, m) > (TODAY.year, TODAY.month) else ""
        lines.append(rf"\emph{{{tex_escape(label)}}}, {tex_escape(text)}, {when}{upcoming}\\")
    return lines, len(files)


def update_talks(tex: str) -> str:
    lines, n_total = build_talk_rows()
    pat = re.compile(r"(\\begin\{longtable\}\{l\}\s*\n)(.*?)(\\end\{longtable\})", re.S)
    if not pat.search(tex):
        warn("talks.tex: longtable not found")
        return tex
    tex = pat.sub(lambda m: m.group(1) + "\n".join(lines) + "\n" + m.group(3), tex, count=1)
    rounded = (n_total // 10) * 10
    return re.sub(r"over \d+ talks", f"over {rounded} talks", tex)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def write(path: Path, old: str, new: str, dry: bool) -> None:
    if old == new:
        print(f"  {path.relative_to(ROOT)}: unchanged")
        return
    if dry:
        sys.stdout.writelines(
            difflib.unified_diff(old.splitlines(True), new.splitlines(True), str(path.relative_to(ROOT)), "updated", n=0)
        )
    else:
        path.write_text(new, encoding="utf-8")
        print(f"  {path.relative_to(ROOT)}: updated")


def build_pdf() -> None:
    """Compile cv/cv_short.tex with latexmk (XeLaTeX) and copy it to files/academic_CV.pdf."""
    if not shutil.which("latexmk"):
        print("latexmk not found: skipping the PDF (the GitHub Action builds it on push).")
        return
    with tempfile.TemporaryDirectory() as tmp:
        shutil.copytree(CV_DIR, tmp, dirs_exist_ok=True)
        cmd = ["latexmk", "-xelatex", "-interaction=nonstopmode", "-halt-on-error", f"{CV_MAIN}.tex"]
        r = subprocess.run(cmd, cwd=tmp, capture_output=True, text=True)
        if r.returncode != 0:
            print(r.stdout[-3000:])
            sys.exit(f"LaTeX build failed (exit {r.returncode}).")
        shutil.copy(Path(tmp) / f"{CV_MAIN}.pdf", PDF_OUT)
    print(f"  {PDF_OUT.relative_to(ROOT)}: rebuilt")


def print_warnings() -> None:
    if warnings:
        print("\nWarnings:")
        for w in warnings:
            print(f"  - {w}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true", help="print a diff instead of writing files")
    ap.add_argument("--no-talks", action="store_true", help="skip regenerating the talks table")
    ap.add_argument("--talks-only", action="store_true", help="only regenerate the talks table (no INSPIRE queries)")
    ap.add_argument("--pdf", action="store_true", help="also rebuild files/academic_CV.pdf")
    args = ap.parse_args()

    talks_path = CV_DIR / "talks.tex"
    if args.talks_only:
        old = talks_path.read_text(encoding="utf-8")
        print("Files:")
        write(talks_path, old, update_talks(old), args.dry_run)
        if args.pdf and not args.dry_run:
            build_pdf()
        print_warnings()
        return

    print(f"Querying INSPIRE for {CONFIG['inspire_author']} ...")
    records = inspire_get(f"a {CONFIG['inspire_author']}")
    print(f"  {len(records)} records")
    by_arxiv = {a: r for r in records for a in arxiv_ids(r)}
    by_title = {normalize_title(r["titles"][0]["title"]): r for r in records if r.get("titles")}

    pubs_path, cv_path, talks_path = CV_DIR / "pubs.tex", CV_DIR / "cv_short.tex", CV_DIR / "talks.tex"
    pubs_old, cv_old, talks_old = (p.read_text(encoding="utf-8") for p in (pubs_path, cv_path, talks_path))

    # Papers cited in the CV but outside the author profile (community white papers).
    wanted = {m.group(1) for t in (pubs_old, cv_old) for m in ARXIV_RE.finditer(mask_comments(t))}
    extra = wanted - by_arxiv.keys()
    if extra:
        by_arxiv.update(fetch_by_arxiv(extra))

    small = [r for r in records if r.get("author_count", 1) <= CONFIG["metrics"]["max_nauthors"]]
    pubs, seen = update_pubs(pubs_old, by_arxiv, by_title)
    pubs = sort_top_cited(pubs, by_arxiv, small)
    pubs = update_metrics(pubs, records)
    pubs = highlight_iowa(pubs)
    cv, seen_cv = update_community_items(cv_old, by_arxiv)
    talks = talks_old if args.no_talks else update_talks(talks_old)

    print("Files:")
    write(pubs_path, pubs_old, pubs, args.dry_run)
    write(cv_path, cv_old, cv, args.dry_run)
    write(talks_path, talks_old, talks, args.dry_run)

    if args.pdf and not args.dry_run:
        build_pdf()

    report_missing(records, seen | seen_cv)
    print_warnings()


if __name__ == "__main__":
    main()
