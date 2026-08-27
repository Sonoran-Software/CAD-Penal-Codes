#!/usr/bin/env python3
"""Build current penal-code candidates from the Open US Law statutes snapshot.

This is a maintainer research tool, not part of the import path. It downloads only
matching rows from the per-state Parquet files and writes its cache under .cache/.
Install DuckDB before running: ``python -m pip install duckdb``.
"""

from __future__ import annotations

import argparse
import csv
import difflib
import html
import io
import json
import re
import subprocess
import sys
import urllib.request
from collections import defaultdict
from pathlib import Path

try:
    import duckdb
except ImportError as exc:  # pragma: no cover - maintainer setup guard
    raise SystemExit("DuckDB is required: python -m pip install duckdb") from exc


ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / ".cache" / "statute_candidates"
INDEX_URL = "https://oss-data-us.vaquill.ai/index.json"
NC_CHAPTER_URLS = {
    "14": "https://www.ncleg.gov/EnactedLegislation/Statutes/HTML/ByChapter/Chapter_14.html",
    "20": "https://www.ncleg.gov/EnactedLegislation/Statutes/HTML/ByChapter/Chapter_20.html",
    "90": "https://www.ncleg.gov/EnactedLegislation/Statutes/HTML/ByChapter/Chapter_90.html",
}
HEADER = ["code", "type", "title", "bondType", "jailTime", "bondAmount"]

# Ordered for roleplay usefulness. Earlier/more specific expressions rank higher.
CATEGORY_PATTERNS: dict[str, tuple[str, ...]] = {
    "homicide": (
        r"capital murder", r"murder", r"manslaughter", r"vehicular homicide",
        r"negligent homicide", r"criminal homicide", r"homicide",
    ),
    "persons": (
        r"aggravated assault", r"assault with .*weapon", r"domestic (?:assault|battery|violence)",
        r"assault", r"aggravated battery", r"battery", r"kidnapping", r"abduction",
        r"false imprisonment", r"unlawful imprisonment", r"human trafficking",
        r"stalking", r"harassment", r"reckless endangerment", r"criminal threats?",
        r"terroristic threats?", r"child abuse", r"elder abuse", r"animal cruelty",
    ),
    "sexual": (
        r"aggravated sexual assault", r"sexual assault", r"sexual battery", r"rape",
        r"sexual abuse", r"indecent exposure", r"public indecency", r"prostitution",
        r"commercial sexual", r"obscene material", r"child pornography",
    ),
    "property": (
        r"armed robbery", r"aggravated robbery", r"robbery", r"home invasion",
        r"burglary", r"breaking and entering", r"motor vehicle theft", r"vehicle theft",
        r"grand (?:theft|larceny)", r"petty (?:theft|larceny)", r"theft", r"larceny",
        r"shoplifting", r"receiving stolen", r"possession of stolen", r"embezzlement",
        r"arson", r"criminal mischief", r"malicious mischief", r"vandalism",
        r"criminal damage",
        r"criminal trespass", r"trespass", r"forgery", r"counterfeit", r"identity theft",
        r"credit card fraud", r"insurance fraud", r"fraud", r"extortion",
    ),
    "drugs": (
        r"trafficking .*controlled", r"delivery .*controlled", r"distribution .*controlled",
        r"manufactur.*controlled", r"possession .*controlled", r"controlled substance",
        r"drug paraphernalia", r"marijuana", r"cannabis", r"narcotic",
    ),
    "weapons": (
        r"unlawful possession .*firearm", r"possession .*firearm", r"prohibited .*weapon",
        r"unlawful .*weapon", r"misconduct involving weapons?", r"carrying .*weapon", r"concealed weapon", r"deadly weapon",
        r"firearm", r"explosive", r"bomb threat", r"brandishing",
    ),
    "justice": (
        r"resisting arrest", r"obstructing .*officer", r"obstruction of justice",
        r"tampering with (?:a )?witness", r"witness tampering", r"intimidat.*witness",
        r"evidence tampering", r"tampering with .*evidence", r"escape", r"bail jumping",
        r"failure to appear", r"perjury", r"false report", r"false information",
        r"impersonat.*officer", r"bribery", r"official misconduct",
    ),
    "public_order": (
        r"disorderly conduct", r"breach of peace", r"public intoxication", r"public drunkenness",
        r"unlawful assembly", r"criminal riot", r"riot", r"loitering", r"prowling",
        r"criminal nuisance", r"disturbing the peace", r"interfer.*emergency",
        r"abuse of (?:a )?corpse", r"desecration", r"gambling",
    ),
    "traffic": (
        r"driving .*influence", r"operating .*intoxicated", r"driving .*impaired",
        r"reckless driving", r"careless driving", r"hit and run", r"leaving .*accident",
        r"fleeing .*officer", r"eluding .*officer", r"evading .*officer", r"vehicular eluding",
        r"driving .*suspended", r"driving .*revoked", r"street racing", r"racing on .*highway",
        r"speeding", r"failure to stop", r"failure to yield", r"seat belt",
    ),
}

CATEGORY_QUOTAS = {
    "homicide": 8,
    "persons": 18,
    "sexual": 10,
    "property": 22,
    "drugs": 10,
    "weapons": 10,
    "justice": 12,
    "public_order": 8,
    "traffic": 12,
}

EXCLUDE_TITLE = re.compile(
        r"\b(?:construction|applicability|procedure|"
    r"jurisdiction|venue|limitations?|registration|reporting|notice|records?|fund|sentence for|"
    r"civil action|civil liability|"
    r"forfeiture|restitution|disposition|seizure|permit|license|legislative findings?|short title|"
    r"powers and duties|allocation|fund|program|training|study|data collection|recordkeeping)\b",
    re.IGNORECASE,
)
TITLE_PREFIX = re.compile(r"^\s*(?:§\s*)?\d[A-Za-z0-9.-]*\s*[.—:]\s*")
EXCLUDE_LEADING = re.compile(
    r"^(?:definitions?|exceptions?|exemptions?|duty to report|reports? of|pretrial release|"
    r"amendment of .* order|immunity for reporting|person making report|failure of .* to make report|"
    r"\(effective .*\b(?:202[7-9]|20[3-9]\d)\b)",
    re.IGNORECASE,
)
EXCLUDE_ALWAYS = re.compile(
    r"\b(?:compromise of|permit to carry|state preemption|regulated by state|repealed)\b",
    re.IGNORECASE,
)
WORD_NUMBERS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
    "seven": 7, "eight": 8, "nine": 9, "ten": 10, "fifteen": 15,
    "twenty": 20, "twenty-five": 25, "thirty": 30, "forty": 40,
    "fifty": 50, "sixty": 60, "ninety": 90,
}


def compiled_match_expression() -> str:
    expressions = [part for patterns in CATEGORY_PATTERNS.values() for part in patterns]
    return "|".join(f"(?:{part})" for part in expressions)


def load_manifest() -> dict:
    request = urllib.request.Request(INDEX_URL, headers={"User-Agent": "CAD-Penal-Codes maintainer audit"})
    with urllib.request.urlopen(request) as response:
        return json.load(response)


def state_urls() -> tuple[dict[str, str], dict]:
    manifest = load_manifest()
    urls: dict[str, str] = {}
    for item in manifest["files"]:
        match = re.fullmatch(r"us_([a-z]{2})_statutes\.parquet", item["file"])
        if match and match.group(1) not in {"dc", "pr"}:
            urls[match.group(1).upper()] = item["url"]
    return urls, manifest


def cache_state(state: str, url: str, snapshot: str, refresh: bool) -> list[dict]:
    CACHE.mkdir(parents=True, exist_ok=True)
    path = CACHE / f"US_{state}.json"
    if path.exists() and not refresh:
        return json.loads(path.read_text(encoding="utf-8"))["rows"]

    query = """
        SELECT citation, citation_short, title_number, title_name, chapter,
               chapter_name, section_number, section_title, display_path,
               text, source_url, last_amended_year, year
        FROM read_parquet(?)
        WHERE act_status = 'in_force'
          AND regexp_matches(
                lower(coalesce(section_title, '') || ' ' || substr(coalesce(text, ''), 1, 1000)),
                ?
              )
    """
    columns = [description[0] for description in duckdb.sql("""
        SELECT 'citation' AS citation, 'citation_short' AS citation_short,
               'title_number' AS title_number, 'title_name' AS title_name,
               'chapter' AS chapter, 'chapter_name' AS chapter_name,
               'section_number' AS section_number, 'section_title' AS section_title,
               'display_path' AS display_path, 'text' AS text,
               'source_url' AS source_url, 0 AS last_amended_year, 0 AS year
    """).description]
    result = duckdb.execute(query, [url, compiled_match_expression()])
    rows = [dict(zip(columns, values)) for values in result.fetchall()]
    payload = {"state": state, "snapshot": snapshot, "source": url, "rows": rows}
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return rows


def cache_north_carolina(refresh: bool) -> list[dict]:
    CACHE.mkdir(parents=True, exist_ok=True)
    path = CACHE / "US_NC.json"
    if path.exists() and not refresh:
        return json.loads(path.read_text(encoding="utf-8"))["rows"]

    rows: list[dict] = []
    heading = re.compile(
        r"&sect;\s*([0-9A-Za-z.-]+)\.\s*(?:&nbsp;)?\s*([^<]+)</span></p>",
        re.IGNORECASE,
    )
    for chapter, url in NC_CHAPTER_URLS.items():
        request = urllib.request.Request(url, headers={"User-Agent": "CAD-Penal-Codes maintainer audit"})
        with urllib.request.urlopen(request) as response:
            raw = response.read().decode("utf-8", errors="replace")
        matches = list(heading.finditer(raw))
        for index, match in enumerate(matches):
            section = html.unescape(match.group(1)).strip()
            title = html.unescape(match.group(2)).strip()
            if re.search(r"\b(?:repealed|reserved)\b", title, re.IGNORECASE):
                continue
            end = matches[index + 1].start() if index + 1 < len(matches) else len(raw)
            body_html = raw[match.end():end]
            body = html.unescape(re.sub(r"<[^>]+>", " ", body_html))
            body = re.sub(r"\s+", " ", body).strip()
            rows.append({
                "citation": f"G.S. § {section}",
                "citation_short": f"G.S. § {section}",
                "title_number": chapter,
                "title_name": "North Carolina General Statutes",
                "chapter": chapter,
                "chapter_name": "",
                "section_number": section,
                "section_title": title,
                "display_path": f"Chapter {chapter} / Section {section}",
                "text": body,
                "source_url": url,
                "last_amended_year": None,
                "year": 2026,
            })
    payload = {"state": "NC", "snapshot": "2026-08-27", "source": list(NC_CHAPTER_URLS.values()), "rows": rows}
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return rows


def clean_title(value: str, section_number: str = "") -> str:
    title = value or ""
    if section_number:
        title = re.sub(rf"^\s*{re.escape(str(section_number))}\s*[.—:-]?\s*", "", title)
    title = re.sub(r"^\s*\d+[A-Za-z0-9.-]*[-.:]\d+[A-Za-z0-9.-]*(?:;\s*version\s+\d+)?\s+", "", title, flags=re.IGNORECASE)
    title = TITLE_PREFIX.sub("", title).strip(" .;:-")
    return re.sub(r"\s+", " ", title)


def clean_citation(value: str) -> str:
    citation = (value or "").replace("\ufffd", "\u00a7").replace("\u00c2", "")
    citation = re.sub(r";\s*version\s+\d+\b", "", citation, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", citation).strip()


def derive_title(row: dict) -> str:
    title = clean_title(row.get("section_title") or "", row.get("section_number") or "")
    if title and not re.fullmatch(r"(?:section|sec\.)\s*[A-Za-z0-9.-]+", title, re.IGNORECASE):
        return title

    sample = re.sub(r"\s+", " ", (row.get("text") or "")[:1000])
    matches: list[tuple[int, int, str]] = []
    for patterns in CATEGORY_PATTERNS.values():
        for pattern_index, pattern in enumerate(patterns):
            match = re.search(pattern, sample, re.IGNORECASE)
            if match:
                matches.append((match.start(), pattern_index, match.group(0)))
    if not matches:
        return title
    _, _, matched = min(matches, key=lambda item: (item[0], item[1], -len(item[2])))
    return matched.strip(" .;:-").title()


def concise_title(title: str) -> str:
    """Keep the offense label and omit source-editor metadata after semicolons."""
    title = title.replace("\u00c2", "").strip()
    title = re.sub(r"^(?:SECTION|Section|Sec\.)\s+[A-Za-z0-9.-]+\.?\s*", "", title)
    return title.split(";", 1)[0].strip()


def code_family(row: dict) -> str:
    citation = clean_citation(row.get("citation_short") or row.get("citation") or "")
    prefix = citation.split("§", 1)[0].strip()
    title_number = str(row.get("title_number") or "").strip()
    return f"{prefix}|{title_number}"


def categorize(title: str) -> tuple[str, int] | None:
    if re.search(r"\b(?:repeal(?:ed)?|effective)\b[^\n]*\b(?:202[7-9]|20[3-9]\d)\b", title, re.IGNORECASE):
        return None
    if EXCLUDE_LEADING.search(title) or EXCLUDE_ALWAYS.search(title):
        return None
    if EXCLUDE_TITLE.search(title) and not re.search(
        r"\b(?:classification|violation|offense|penalt|crime)\w*\b", title, re.IGNORECASE
    ):
        return None
    folded = title.casefold()
    if re.search(r"\bfalse report(?:ing)?\b", folded):
        return "justice", 10_050
    best: tuple[int, str, int] | None = None
    for category, patterns in CATEGORY_PATTERNS.items():
        for pattern_index, pattern in enumerate(patterns):
            match = re.search(pattern, folded, re.IGNORECASE)
            if match:
                specificity = len(match.group(0))
                score = 10_000 - pattern_index
                if best is None or specificity > best[0]:
                    best = (specificity, category, score)
                break
    return (best[1], best[2]) if best else None


def classify(text: str, title: str) -> str:
    folded = f"{title}\n{text}".casefold()
    felony = bool(re.search(r"\b(?:is|constitutes|guilty of|classified as|class\s+\w+)\b[^.\n]{0,55}\bfelony\b|\bfelony of the\b", folded))
    misdemeanor = bool(re.search(r"\b(?:is|constitutes|guilty of|classified as|class\s+\w+)\b[^.\n]{0,55}\bmisdemeanor\b|\bmisdemeanor of the\b", folded))
    violation = bool(re.search(r"\b(?:traffic )?(?:infraction|violation)\b", folded))
    if felony and misdemeanor:
        return "Felony/Misdemeanor"
    if felony:
        return "Felony"
    if misdemeanor:
        return "Misdemeanor"
    if violation:
        return "Infraction"
    if re.search(r"murder|manslaughter|homicide|kidnapping|rape|sexual assault|robbery|burglary|arson|human trafficking", title, re.IGNORECASE):
        return "Felony"
    return "Misdemeanor"


def number(value: str) -> int | None:
    value = value.casefold().strip()
    if value.isdecimal():
        return int(value)
    return WORD_NUMBERS.get(value)


def jail_time(text: str) -> str:
    compact = re.sub(r"\s+", " ", text or "")
    range_match = re.search(
        r"(?:imprison(?:ed|ment)|confin(?:ed|ement))[^.;]{0,140}?not less than\s+"
        r"([\w-]+)\s+(days?|months?|years?)[^.;]{0,80}?(?:nor|and) (?:not )?more than\s+"
        r"([\w-]+)\s+\2",
        compact,
        re.IGNORECASE,
    )
    if range_match:
        low, high = number(range_match.group(1)), number(range_match.group(3))
        unit = range_match.group(2).capitalize()
        if low is not None and high is not None:
            return f"{low}-{high} {unit}"

    max_match = re.search(
        r"(?:imprison(?:ed|ment)|confin(?:ed|ement))[^.;]{0,160}?"
        r"(?:not (?:to exceed|more than)|up to|maximum (?:of )?)\s+([\w-]+)\s+(days?|months?|years?)",
        compact,
        re.IGNORECASE,
    )
    if max_match:
        maximum = number(max_match.group(1))
        if maximum is not None:
            return f"Up to {maximum} {max_match.group(2).capitalize()}"
    return "Varies by Classification"


def bond_defaults(charge_type: str, category: str, title: str) -> tuple[str, int]:
    if charge_type == "Infraction":
        return "Personal Recognizance", 0
    if charge_type == "Misdemeanor":
        return "Personal Recognizance", 5000
    serious = bool(re.search(r"murder|rape|sexual assault|kidnapping|human trafficking", title, re.IGNORECASE))
    violent = category in {"homicide", "sexual"} or bool(re.search(r"aggravated|armed|deadly weapon", title, re.IGNORECASE))
    if serious:
        amount = 500000
    elif violent:
        amount = 250000
    elif charge_type == "Felony/Misdemeanor":
        amount = 25000
    else:
        amount = 100000
    return "State Bail Bond", amount


def is_offense(text: str) -> bool:
    """Require language showing the section creates or grades an offense."""
    compact = re.sub(r"\s+", " ", text or "")
    return bool(re.search(
        r"\b(?:is guilty of|shall be guilty of|commits?\s+(?:(?:a|an|the)\s+)?[a-z]|"
        r"is (?:a|an) (?:class|level|degree)[^.;]{0,40}(?:felony|misdemeanor)|"
        r"constitutes? (?:a|an) (?:felony|misdemeanor|offense|infraction|violation)|"
        r"is punishable by|shall be punished by|is (?:the )?unlawful\b|it is unlawful for (?:a )?person|"
        r"a person (?:may|shall) not)\b",
        compact,
        re.IGNORECASE,
    ))


def select_rows(rows: list[dict], limit: int) -> list[dict]:
    prepared: list[tuple[str, int, dict]] = []
    seen: set[str] = set()
    for row in rows:
        title = derive_title(row)
        category_score = categorize(title)
        citation = clean_citation(row.get("citation_short") or row.get("citation") or "")
        if not category_score or not citation or not title:
            continue
        category, score = category_score
        key = citation.casefold()
        if key in seen:
            continue
        seen.add(key)
        text = row.get("text") or ""
        if not is_offense(text):
            continue
        score += min(int(row.get("word_count") or 0), 500) // 100
        prepared.append((category, score, {**row, "_title": title, "_citation": citation, "_category": category}))

    # Most states place ordinary crimes in one concentrated code title and traffic
    # offenses in another. This removes family-law, licensing, military, and agency
    # provisions whose headings merely mention an offense.
    core_counts: dict[str, int] = defaultdict(int)
    category_title_counts: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for category, _, row in prepared:
        family = code_family(row)
        category_title_counts[category][family] += 1
        if category not in {"drugs", "traffic"}:
            core_counts[family] += 1
    largest_core = max(core_counts.values(), default=0)
    core_titles = {
        title for title, count in core_counts.items()
        if count >= max(5, int(largest_core * 0.25))
    }
    special_titles: dict[str, set[str]] = {}
    for category in ("drugs", "traffic"):
        ranked = sorted(category_title_counts[category].items(), key=lambda item: (-item[1], item[0]))
        special_titles[category] = {title for title, count in ranked[:2] if count >= 2}

    by_category: dict[str, list[tuple[int, dict]]] = defaultdict(list)
    for category, score, row in prepared:
        family = code_family(row)
        allowed = family in core_titles
        if category in special_titles:
            allowed = allowed or family in special_titles[category]
        if allowed:
            by_category[category].append((score, row))

    selected: list[dict] = []
    for category in CATEGORY_PATTERNS:
        candidates = sorted(by_category[category], key=lambda item: (-item[0], item[1]["_citation"]))
        selected.extend(row for _, row in candidates[: CATEGORY_QUOTAS[category]])

    selected = selected[:limit]
    output: list[dict] = []
    for row in selected:
        charge_type = classify(row.get("text") or "", row["_title"])
        bond_type, bond_amount = bond_defaults(charge_type, row["_category"], row["_title"])
        output.append({
            "code": row["_citation"],
            "type": charge_type,
            "title": row["_title"],
            "bondType": bond_type,
            "jailTime": jail_time(row.get("text") or ""),
            "bondAmount": str(bond_amount),
            "_category": row["_category"],
            "_source_url": row.get("source_url") or "",
            "_source_year": row.get("year"),
        })
    return output


def write_csv(state: str, rows: list[dict]) -> None:
    path = ROOT / f"US_{state}.csv"
    handle = io.StringIO(newline="")
    writer = csv.DictWriter(handle, fieldnames=HEADER, lineterminator="\n", extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    path.write_text(handle.getvalue().rstrip("\r\n"), encoding="utf-8", newline="")


def citation_keys(value: str) -> set[str]:
    value = re.sub(r"^\([A-Z]{2}\)", "", value.strip(), flags=re.IGNORECASE)
    tokens = re.findall(r"\d[A-Za-z0-9]*(?:[-.][A-Za-z0-9]+)*(?:\([A-Za-z0-9]+\))*", value)
    keys: set[str] = set()
    for token in tokens:
        normalized = re.sub(r"[^a-z0-9]", "", token.casefold())
        if len(normalized) >= 3:
            keys.add(normalized)
        parts = re.split(r"[-.]", token, maxsplit=1)
        if len(parts) == 2:
            suffix = re.sub(r"[^a-z0-9]", "", parts[1].casefold())
            if len(suffix) >= 3:
                keys.add(suffix)
    return keys


def title_similarity(left: str, right: str) -> float:
    clean_left = re.sub(r"[^a-z0-9 ]", " ", left.casefold())
    clean_right = re.sub(r"[^a-z0-9 ]", " ", right.casefold())
    left_words = {word for word in clean_left.split() if len(word) > 2}
    right_words = {word for word in clean_right.split() if len(word) > 2}
    overlap = len(left_words & right_words) / max(1, len(left_words))
    sequence = difflib.SequenceMatcher(None, clean_left, clean_right).ratio()
    return overlap * 0.7 + sequence * 0.3


def normalize_existing_row(row: dict) -> dict:
    charge_type = (row.get("type") or "Misdemeanor").strip()
    if charge_type not in {"Felony", "Misdemeanor", "Infraction", "Violation", "Felony/Misdemeanor"}:
        charge_type = "Felony/Misdemeanor" if "/" in charge_type else "Misdemeanor"
    amount = (row.get("bondAmount") or "").strip()
    if not amount.isascii() or not amount.isdecimal():
        amount = "0"
    bond_type = "Personal Recognizance" if charge_type in {"Misdemeanor", "Infraction", "Violation"} else "State Bail Bond"
    return {
        "code": (row.get("code") or "").strip(),
        "type": charge_type,
        "title": (row.get("title") or "").strip(),
        "bondType": bond_type,
        "jailTime": (row.get("jailTime") or "Varies by Classification").strip(),
        "bondAmount": amount,
    }


def load_existing_rows(state: str, baseline_ref: str | None) -> list[dict]:
    path = ROOT / f"US_{state}.csv"
    if baseline_ref:
        result = subprocess.run(
            ["git", "show", f"{baseline_ref}:{path.name}"],
            cwd=ROOT,
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8-sig",
        )
        reader = csv.DictReader(result.stdout.splitlines())
        return [normalize_existing_row(row) for row in reader]
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return [normalize_existing_row(row) for row in csv.DictReader(handle)]


def verified_existing(state: str, source_rows: list[dict] | None, baseline_ref: str | None) -> tuple[list[dict], int]:
    existing = load_existing_rows(state, baseline_ref)

    if source_rows is None:
        # The snapshot lacks Georgia and North Carolina; retain their curated rows
        # for separate official-source review.
        unique: dict[str, dict] = {}
        for row in existing:
            row["_verified"] = False
            unique.setdefault(row["code"].casefold(), row)
        return list(unique.values()), 0

    candidates: list[tuple[set[str], dict]] = []
    for source in source_rows:
        source_heading = clean_title(
            source.get("section_title") or "",
            source.get("section_number") or "",
        )
        if re.search(r"\b(?:repeal(?:ed)?|effective)\b[^\n]*\b(?:202[7-9]|20[3-9]\d)\b", source_heading, re.IGNORECASE):
            continue
        keys = citation_keys(source.get("citation_short") or source.get("citation") or "")
        keys |= citation_keys(str(source.get("section_number") or ""))
        if keys:
            candidates.append((keys, source))

    output: list[dict] = []
    verified_count = 0
    seen: set[str] = set()
    for row in existing:
        row_keys = citation_keys(row["code"])
        possible = [(keys, source) for keys, source in candidates if row_keys & keys]
        best_source = None
        best_score = 0.0
        for _, source in possible:
            source_title = derive_title(source)
            comparison = source_title
            if not comparison or re.fullmatch(r"(?:section|sec\.)\s*[A-Za-z0-9.-]+", comparison, re.IGNORECASE):
                comparison = (source.get("text") or "")[:600]
            score = title_similarity(row["title"], comparison)
            if score > best_score:
                best_score = score
                best_source = source
        if best_source is not None and best_score >= 0.28:
            verified_count += 1
            row["_verified"] = True
            source_title = clean_title(
                best_source.get("section_title") or "",
                best_source.get("section_number") or "",
            )
            if (
                source_title
                and not re.fullmatch(r"(?:section|sec\.)\s*[A-Za-z0-9.-]+", source_title, re.IGNORECASE)
                and not EXCLUDE_LEADING.search(source_title)
            ):
                row["title"] = concise_title(source_title)
            old_type = row["type"]
            row["type"] = classify(best_source.get("text") or "", row["title"])
            row["bondType"] = (
                "Personal Recognizance"
                if row["type"] in {"Misdemeanor", "Infraction", "Violation"}
                else "State Bail Bond"
            )
            if row["type"] != old_type:
                row["jailTime"] = jail_time(best_source.get("text") or "")
                category_match = categorize(row["title"])
                category = category_match[0] if category_match else "persons"
                _, amount = bond_defaults(row["type"], category, row["title"])
                row["bondAmount"] = str(amount)
            row["code"] = clean_citation(best_source.get("citation_short") or best_source.get("citation") or row["code"])
        else:
            row["_verified"] = False
        key = row["code"].casefold()
        if key not in seen:
            seen.add(key)
            output.append(row)
    return output, verified_count


def merge_rows(selected: list[dict], existing: list[dict], limit: int) -> list[dict]:
    merged: list[dict] = []
    seen_codes: set[str] = set()
    for source in (selected, existing):
        for row in source:
            clean_row = {key: str(row[key]) for key in HEADER}
            clean_row["title"] = concise_title(clean_row["title"])
            code_key = clean_row["code"].casefold()
            if code_key in seen_codes:
                continue
            seen_codes.add(code_key)
            merged.append(clean_row)
            if len(merged) >= limit:
                return merged
    return merged


def has_descriptive_headings(rows: list[dict]) -> bool:
    if not rows:
        return False
    sample = rows[: min(len(rows), 500)]
    descriptive = 0
    for row in sample:
        raw = clean_title(row.get("section_title") or "", row.get("section_number") or "")
        if raw and not re.fullmatch(r"(?:section|sec\.)\s*[A-Za-z0-9.-]+", raw, re.IGNORECASE):
            descriptive += 1
    return descriptive / len(sample) >= 0.3


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("states", nargs="*", help="two-letter state abbreviations")
    parser.add_argument("--all", action="store_true", help="process every available state")
    parser.add_argument("--refresh", action="store_true", help="refresh cached statute matches")
    parser.add_argument("--write", action="store_true", help="replace state CSVs with selected rows")
    parser.add_argument("--merge-existing", action="store_true", help="merge current source rows with verified existing entries")
    parser.add_argument("--limit", type=int, default=100)
    parser.add_argument("--baseline-ref", help="read human-curated existing rows from a Git ref, such as HEAD")
    args = parser.parse_args()

    urls, manifest = state_urls()
    states = sorted(path.stem.removeprefix("US_") for path in ROOT.glob("US_*.csv")) if args.all else [state.upper() for state in args.states]
    if not states:
        parser.error("provide state abbreviations or --all")

    for state in states:
        if state == "NC":
            candidates = cache_north_carolina(args.refresh)
        elif state in urls:
            candidates = cache_state(state, urls[state], manifest["snapshot_date"], args.refresh)
        else:
            candidates = None
        selected = select_rows(candidates or [], args.limit)
        counts: dict[str, int] = defaultdict(int)
        for row in selected:
            counts[row["_category"]] += 1
        print(f"{state}: {len(candidates or [])} candidates -> {len(selected)} selected {dict(counts)}")
        existing, verified_count = verified_existing(state, candidates, args.baseline_ref)
        if args.merge_existing:
            # Generic-heading jurisdictions are safer with their human-curated labels;
            # the fresh statute rows still verify that their citations remain in force.
            trustworthy_selected = selected if len(selected) >= 40 and has_descriptive_headings(candidates or []) else []
            verified_rows = [row for row in existing if row.get("_verified")]
            unverified_rows = [row for row in existing if not row.get("_verified")]
            if trustworthy_selected:
                selected = merge_rows(verified_rows, trustworthy_selected, args.limit)
                if len(selected) < 40:
                    selected = merge_rows(selected, unverified_rows, args.limit)
            else:
                selected = merge_rows(verified_rows, unverified_rows, args.limit)
            print(f"{state}: {verified_count}/{len(existing)} existing rows matched current source; {len(selected)} final rows")
        if args.write:
            write_csv(state, selected)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
