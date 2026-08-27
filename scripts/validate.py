#!/usr/bin/env python3
"""Validate every Sonoran CAD penal-code CSV against the import contract."""

from __future__ import annotations

import csv
import re
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
EXPECTED_HEADER = ["code", "type", "title", "bondType", "jailTime", "bondAmount"]
STATE_FILE = re.compile(r"US_[A-Z]{2}\.csv")
INTERNATIONAL_FILES = {"AU_NSW.csv", "CA.csv", "GB_EAW.csv", "NZ.csv"}
ALLOWED_TYPES = {
    "Either-way",
    "Felony",
    "Felony/Misdemeanor",
    "Hybrid",
    "Imprisonable",
    "Indictable",
    "Indictable-only",
    "Infraction",
    "Misdemeanor",
    "Non-imprisonable",
    "Summary",
    "Violation",
}
ALLOWED_BOND_TYPES = {"Court Determined", "State Bail Bond", "Personal Recognizance"}
MIN_ROWS = 35
MAX_ROWS = 200


def validate_file(path: Path) -> list[str]:
    errors: list[str] = []
    raw = path.read_bytes()
    if raw.startswith(b"\xef\xbb\xbf"):
        errors.append("must be UTF-8 without a byte-order mark")
    if b"\r\n" not in raw and b"\n" not in raw:
        errors.append("does not contain line breaks")

    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        return [f"is not valid UTF-8: {exc}"]

    if text.startswith(("\n", "\r")):
        errors.append("starts with a blank line")
    # The CAD importer does not enable Papa Parse's skipEmptyLines option, so a
    # conventional final line break is imported as an empty penal-code row.
    if text.endswith(("\n", "\r")):
        errors.append("ends with a line break (the CAD importer treats it as a blank row)")

    reader = csv.DictReader(text.splitlines())
    if reader.fieldnames != EXPECTED_HEADER:
        errors.append(f"header must be {','.join(EXPECTED_HEADER)}")
        return errors

    rows = list(reader)
    if not MIN_ROWS <= len(rows) <= MAX_ROWS:
        errors.append(f"contains {len(rows)} rows; expected {MIN_ROWS}-{MAX_ROWS}")

    seen_codes: set[str] = set()
    for line_number, row in enumerate(rows, start=2):
        extras = row.get(None)
        if extras:
            errors.append(f"line {line_number}: has extra columns {extras!r}")

        for field in EXPECTED_HEADER:
            value = row.get(field)
            if value is None or not value.strip():
                errors.append(f"line {line_number}: {field} is blank")

        code = (row.get("code") or "").strip()
        folded_code = code.casefold()
        if folded_code in seen_codes:
            errors.append(f"line {line_number}: duplicate code {code!r}")
        seen_codes.add(folded_code)

        charge_type = (row.get("type") or "").strip()
        if charge_type and charge_type not in ALLOWED_TYPES:
            errors.append(f"line {line_number}: unsupported type {charge_type!r}")

        bond_type = (row.get("bondType") or "").strip()
        if bond_type and bond_type not in ALLOWED_BOND_TYPES:
            errors.append(f"line {line_number}: unsupported bondType {bond_type!r}")

        amount = (row.get("bondAmount") or "").strip()
        if amount and (not amount.isascii() or not amount.isdecimal()):
            errors.append(f"line {line_number}: bondAmount must be a nonnegative integer")

        for field in EXPECTED_HEADER:
            value = row.get(field) or ""
            if "\r" in value or "\n" in value:
                errors.append(f"line {line_number}: {field} contains a line break")

    return errors


def main() -> int:
    state_files = sorted(path for path in ROOT.glob("US_*.csv") if STATE_FILE.fullmatch(path.name))
    expected_international_files = sorted(ROOT / filename for filename in INTERNATIONAL_FILES)
    international_files = [path for path in expected_international_files if path.is_file()]
    files = state_files + international_files
    errors: list[str] = []
    if len(state_files) != 50:
        errors.append(f"repository: found {len(state_files)} state CSVs; expected 50")
    for path in expected_international_files:
        if not path.is_file():
            errors.append(f"repository: missing international CSV {path.name}")

    total_rows = 0
    for path in files:
        file_errors = validate_file(path)
        with path.open("r", encoding="utf-8", newline="") as handle:
            total_rows += sum(1 for _ in csv.DictReader(handle))
        errors.extend(f"{path.name}: {message}" for message in file_errors)

    if errors:
        print(f"Validation failed with {len(errors)} error(s):", file=sys.stderr)
        for error in errors:
            print(f"- {error}", file=sys.stderr)
        return 1

    print(f"Validated {len(files)} jurisdiction CSVs and {total_rows} penal-code rows.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
