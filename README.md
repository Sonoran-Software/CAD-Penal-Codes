# Sonoran CAD Penal Code CSVs

Curated, roleplay-focused penal-code imports for all 50 U.S. states plus Canada,
England and Wales, New South Wales, and New Zealand. The lists favor offenses
commonly needed by patrol, investigations, corrections, and dispatch roleplay
instead of attempting to reproduce every statute.

## Importing

Import the CSV for the jurisdiction you want from **Admin > Penal Codes** in
Sonoran CAD. U.S. state files use `US_XX.csv`; the international files are:

- `CA.csv` — Canada
- `GB_EAW.csv` — England and Wales
- `AU_NSW.csv` — New South Wales, Australia
- `NZ.csv` — New Zealand

Every file uses this exact header:

```csv
code,type,title,bondType,jailTime,bondAmount
```

`bondAmount` must be a nonnegative whole number. The other five fields must be
nonempty strings. Codes are unique within each file, CSV special characters are
quoted, files are UTF-8 without a byte-order mark, and there are no blank rows.
Files intentionally have no final line break because the current CAD importer
otherwise parses it as an empty penal-code row.

Run the same strict checks used in CI before committing an update:

```shell
python scripts/validate.py
```

## Scope and legal-data policy

- Each jurisdiction contains a practical selection of roughly 35-100 offenses.
  A smaller accurate list is preferred over padding a file with obscure sections.
- Statutory citations and offense headings were audited against an August 14,
  2026 snapshot of current statutes whose records link back to state sources.
- North Carolina was additionally generated from the General Assembly's current
  Chapter 14 (Criminal Law), Chapter 20 (Motor Vehicles), and Chapter 90
  (Medicine and Allied Occupations) publications.
- Georgia was reviewed against the Georgia General Assembly's 2026 summary of
  changes to Titles 16 and 40.
- A statute that covers multiple grades is labeled `Felony/Misdemeanor` rather
  than being duplicated under the same code. Sentencing fields say
  `Varies by Classification` where the offense statute relies on separate
  sentencing rules or circumstances.
- International files use local classifications such as `Hybrid`, `Either-way`,
  `Indictable`, `Summary`, and `Imprisonable` instead of forcing every offence
  into U.S. felony and misdemeanor labels.
- Australia and the United Kingdom do not have one uniform penal code. The
  Australian example is specifically for New South Wales, and the UK example is
  specifically for England and Wales.

These files are roleplay configuration examples, not legal advice or charging
guidance. State law changes continuously, local charging policies differ, and
real bail is set under state law and court rules rather than by these CSVs.

## Gameplay bond defaults

`bondType` and `bondAmount` are required by the Sonoran CAD import model, but
there is generally no single statewide cash-bail schedule that applies to every
court and defendant. The values in this repository are editable gameplay
defaults:

- `State Bail Bond` is used for felony or variable-grade offenses.
- `Personal Recognizance` is used for misdemeanors, violations, and infractions.
- `bondAmount` is a roleplay preset only; `0` means no cash amount is suggested.
- International examples use `Court Determined` and a `0` amount because bail
  decisions do not map to one official cash schedule across those jurisdictions.

Community administrators should adapt these fields to their server economy and
court workflow. They should not describe the presets as official state bail.

## Data sources and attribution

The principal research source is [Open US Law](https://www.vaquill.ai/open-us-law),
snapshot `v2026.08` dated August 14, 2026. Its state-statute records are derived
from and link to the publishing state authorities. Open US Law data is licensed
under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).

North Carolina source publications:

- [Chapter 14 - Criminal Law](https://www.ncleg.gov/EnactedLegislation/Statutes/HTML/ByChapter/Chapter_14.html)
- [Chapter 20 - Motor Vehicles](https://www.ncleg.gov/EnactedLegislation/Statutes/HTML/ByChapter/Chapter_20.html)
- [Chapter 90 - Medicine and Allied Occupations](https://www.ncleg.gov/EnactedLegislation/Statutes/HTML/ByChapter/Chapter_90.html)

Georgia source publication:

- [2026 General Statutes summary](https://www.legis.ga.gov/general-statutes)

International source publications (reviewed August 27, 2026):

- Canada: [Criminal Code](https://laws-lois.justice.gc.ca/eng/acts/C-46/) and
  [Controlled Drugs and Substances Act](https://laws-lois.justice.gc.ca/eng/acts/C-38.8/)
- England and Wales: current legislation at
  [legislation.gov.uk](https://www.legislation.gov.uk/), including the Theft Act
  1968, Offences Against the Person Act 1861, Sexual Offences Act 2003, Road
  Traffic Act 1988, Firearms Act 1968, and other Acts cited in the CSV
- New South Wales: [Crimes Act 1900](https://legislation.nsw.gov.au/view/whole/html/inforce/current/act-1900-040),
  [Drug Misuse and Trafficking Act 1985](https://legislation.nsw.gov.au/view/whole/html/inforce/current/act-1985-226),
  [Road Transport Act 2013](https://legislation.nsw.gov.au/view/whole/html/inforce/current/act-2013-018),
  [Firearms Act 1996](https://legislation.nsw.gov.au/view/whole/html/inforce/current/act-1996-046),
  and [Summary Offences Act 1988](https://legislation.nsw.gov.au/view/whole/html/inforce/current/act-1988-025)
- New Zealand: [Crimes Act 1961](https://www.legislation.govt.nz/act/public/1961/0043/latest/whole.html),
  [Summary Offences Act 1981](https://www.legislation.govt.nz/act/public/1981/0113/latest/whole.html),
  [Land Transport Act 1998](https://www.legislation.govt.nz/act/public/1998/0110/latest/whole.html),
  [Misuse of Drugs Act 1975](https://www.legislation.govt.nz/act/public/1975/0116/latest/whole.html),
  and [Arms Act 1983](https://www.legislation.govt.nz/act/public/1983/0044/latest/whole.html)

The research helper is reproducible but is not required for normal validation:

```shell
python -m pip install duckdb
python scripts/research_statutes.py --all --refresh --merge-existing
```

Review generated selections before passing `--write`; automated keyword ranking
is a research aid, not a substitute for maintainer judgment.

The four international CSVs can be reproduced after a reviewed data update with:

```shell
python scripts/generate_international.py
```
