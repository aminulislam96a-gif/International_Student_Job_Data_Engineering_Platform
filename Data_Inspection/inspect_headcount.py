
import ast
import json
import re
from pathlib import Path
from collections import Counter, defaultdict
from urllib.parse import urlparse


ROOT = Path(__file__).resolve().parents[1]
RAW_FOLDER = ROOT / "data" / "raw" / "headcount"
EXTRACTION_FILE = ROOT / "Data_Extraction" / "headcount.py"

US_COUNTRIES = {
    "US", "USA", "UNITED STATES",
    "UNITED STATES OF AMERICA"
}

US = r"(?:u\.?\s*s\.?|united states|american)"
CITIZEN = rf"{US}\s+citizen(?:ship)?"

CITIZEN_PATTERNS = [
    rf"\b(?:must|need|require[ds]?)\s+(?:to\s+)?be\s+(?:(?:a|an|current)\s+)*{CITIZEN}\b",
    rf"\b{US}\s+citizenship\s+(?:is\s+)?(?:required|mandatory)\b",
    rf"\b(?:requires?|requiring)\b.{{0,50}}\b{US}\s+citizenship\b",
    rf"\b{US}\s+citizens?\s+only\b",
    rf"\bonly\s+{US}\s+citizens\b",
    rf"\b(?:applicants|candidates)\s+must\s+be\s+{US}\s+citizens\b",
]

US_PERSON = [
    r"\bmust\s+be\s+(?:a\s+)?u\.?s\.?\s+person\b",
    r"\bu\.?s\.?\s+persons?\s+only\b",
    r"\bu\.?s\.?\s+person\s+status\s+(?:is\s+)?required\b",
]

GREEN_CARD = [
    r"\b(?:must|required|requires?|need)\b.{0,90}\b(?:green\s*card|permanent\s+residen(?:t|cy))\b",
    r"\b(?:green\s*card|permanent\s+residen(?:t|cy))\b.{0,60}\b(?:required|mandatory|only)\b",
    r"\b(?:citizens?|permanent\s+residents?|green\s*card\s+holders?)\s+only\b",
]

CLEARANCE = [
    r"\b(?:active|current|existing)\b.{0,65}\b(?:security\s+)?clearance\b",
    r"\b(?:must|shall)\s+(?:already\s+)?(?:have|hold|possess)\b.{0,85}\b(?:security\s+)?clearance\b",
    r"\b(?:secret|top[ -]?secret|ts\s*/\s*sci)\b.{0,40}\bclearance\b.{0,40}\b(?:required|mandatory)\b",
    r"\brequired\s+(?:security\s+)?clearance\s*:\s*(?:secret|top[ -]?secret|ts\s*/\s*sci)\b",
]

CAN_OBTAIN = [
    r"\b(?:ability|eligible|eligibility|able|willing)\s+to\s+obtain\b",
    r"\bcan\s+obtain\b",
    r"\bcapable\s+of\s+obtaining\b",
]

REQUIRED_NOW = [
    r"\bmust\s+(?:currently|already)\s+(?:have|hold|possess)\b",
    r"\bcurrently\s+(?:hold|possess)\b",
    r"\b(?:active|current|existing)\b.{0,65}\bclearance\s+(?:is\s+)?required\b",
    r"\bclearance\b.{0,50}\b(?:at\s+time\s+of\s+hire|prior\s+to\s+start)\b",
]

F1 = [
    r"\b(?:will\s+not|do\s+not|does\s+not|cannot|can't)\s+(?:accept|hire|consider|employ)\b.{0,120}\b(?:f\s*-?\s*1|opt|cpt)\b",
    r"\b(?:f\s*-?\s*1|opt|cpt|stem\s+opt)\s+(?:students?|candidates?|applicants?)\s+(?:are\s+)?not\s+(?:eligible|accepted|considered)\b",
    r"\b(?:must\s+not|cannot)\b.{0,100}\bwork\s+authorization\s+based\s+on\s+(?:opt|cpt)\b",
    r"\b(?:opt|cpt)\b.{0,90}\b(?:not\s+permitted|not\s+accepted|not\s+eligible)\b",
]

POSITIVE = [
    r"\b(?:cpt|pre[ -]?opt|stem\s*opt|opt)\b.{0,55}\b(?:welcome|accepted|eligible|invited|encouraged|may\s+apply)\b"
]

OPTIONAL = [
    r"\bpreferred\b",
    r"\bdesired\b",
    r"\bnice\s+to\s+have\b",
    r"\ba\s+plus\b",
]

VERIFIED_RELATED = {
    "leidos": {
        "leidos qtc health services",
    },
    "mars": {
        "mars veterinary health",
        "mars wrigley conf mcna",
        "mars food us",
    },
}

VERIFIED_UNRELATED = {
    "hilton": {
        "hilton grand vacations",
        "bayshore on hilton head",
    },
    "mars": {
        "mars energy solutions",
        "glicksman mars dental",
    },
}


def get_value(item):
    if isinstance(item, dict) and "state" in item:
        return item.get("value")
    return item


def matches(patterns, text):
    return any(
        re.search(pattern, str(text or ""), re.IGNORECASE)
        for pattern in patterns
    )


def clean_text(value):
    text = get_value(value)

    if not isinstance(text, str):
        return ""

    text = text.replace("\u00a0", " ")
    text = re.sub(r"[*_`#]", "", text)

    return "\n".join(
        " ".join(line.split())
        for line in text.splitlines()
    )


def company_key(name):
    return re.sub(
        r"[^a-z0-9]+", "_",
        str(name or "").casefold()
    ).strip("_")


def clean_company(name):
    name = str(get_value(name) or "").casefold()
    name = name.replace("_united states", "")
    name = re.sub(r"[^a-z0-9]+", " ", name)

    name = re.sub(
        r"\b(?:incorporated|inc|corporation|corp|llc|ltd)\b",
        "",
        name
    )

    return " ".join(name.split())


# Read the current company list without executing the extraction script.
def load_configured_companies():
    with EXTRACTION_FILE.open("r", encoding="utf-8-sig") as f:
        tree = ast.parse(f.read(), filename=str(EXTRACTION_FILE))

    companies = None

    for node in tree.body:
        if not isinstance(node, (ast.Assign, ast.AnnAssign)):
            continue

        if isinstance(node, ast.Assign):
            names = [
                target.id
                for target in node.targets
                if isinstance(target, ast.Name)
            ]
        else:
            names = (
                [node.target.id]
                if isinstance(node.target, ast.Name)
                else []
            )

        if not any(
            name in ("companies", "COMPANIES")
            for name in names
        ):
            continue

        try:
            value = ast.literal_eval(node.value)
        except (ValueError, TypeError, SyntaxError):
            raise ValueError(
                "Headcount company list must be a simple Python list"
            )

        if not isinstance(value, (list, tuple)):
            raise ValueError("Invalid Headcount company list")

        companies = value

    if not companies:
        raise ValueError(
            "No company list found in Data_Extraction/headcount.py"
        )

    configured = {}

    for name in companies:
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Invalid company name in Headcount config")

        key = company_key(name)

        if key in configured:
            raise ValueError(
                f"Duplicate configured company: {name}"
            )

        configured[key] = name.strip()

    return configured


def check_employer(company, employer):
    expected = clean_company(company)
    actual = clean_company(employer)

    if not actual:
        return "UNVERIFIED"

    if expected == actual:
        return "MATCH"

    if actual in VERIFIED_RELATED.get(expected, set()):
        return "MATCH"

    if actual in VERIFIED_UNRELATED.get(expected, set()):
        return "UNRELATED"

    return "UNVERIFIED"


def check_location(job):
    locations = get_value(job.get("locations")) or []

    if not isinstance(locations, list) or not locations:
        return "UNKNOWN"

    has_foreign = False
    has_unknown = False

    for item in locations:
        location = get_value(item)

        if not isinstance(location, dict):
            has_unknown = True
            continue

        country = str(
            get_value(location.get("country")) or ""
        ).strip().upper()

        if country in US_COUNTRIES:
            return "US"

        if len(country) == 2 and country.isalpha():
            has_foreign = True

        elif country:
            has_unknown = True

        else:
            has_unknown = True

    if has_unknown:
        return "UNKNOWN"

    if has_foreign:
        return "OUTSIDE_US"

    return "UNKNOWN"


def check_application(job):
    postings = get_value(job.get("postings")) or []

    if not isinstance(postings, list) or not postings:
        return "UNKNOWN"

    has_listed = False
    has_unknown = False
    has_invalid = False

    for item in postings:
        posting = get_value(item)

        if not isinstance(posting, dict):
            has_unknown = True
            continue

        status = str(
            get_value(posting.get("posting_status")) or ""
        ).strip().lower()

        if status == "listed":
            has_listed = True

            url = (
                get_value(posting.get("application_url"))
                or get_value(posting.get("posting_url"))
            )

            if not isinstance(url, str) or not url.strip():
                has_unknown = True
                continue

            parsed = urlparse(url)

            if parsed.scheme in ("http", "https") and parsed.hostname:
                return "VALID"

            has_invalid = True

        elif status in ("not_listed", "unlisted", "closed"):
            continue

        else:
            has_unknown = True

    if has_listed and has_invalid:
        return "INVALID"

    if has_listed or has_unknown:
        return "UNKNOWN"

    return "NOT_LISTED"


def check_posting(title, description):
    if matches([
        r"\bconfidential\s+requisition\b",
        r"\bgeneral\s+application\b",
        r"\btalent\s+(?:network|pool|community)\b",
        r"\bfuture\s+opportunities\b",
    ], title):
        return "Not a specific job opening"

    if matches([
        r"\bnot\s+an\s+actual\s+job\s+opening\b",
        r"\bfor\s+administrative\s+purposes\s+only\b",
        r"\binternal\s+(?:applicants|candidates)\s+only\b",
        r"\bopen\s+only\s+to\s+current\s+employees\b",
    ], clean_text(description)):
        return "Internal or administrative posting"

    return None


def check_description(description):
    restrictions = set()
    positive = False
    preferred = False

    for line in clean_text(description).splitlines():
        if not line:
            continue

        if matches(POSITIVE, line):
            positive = True

        if matches([
            r"^(?:preferred|desired|additional)\s+qualifications?\s*:?\s*$",
            r"^(?:nice\s+to\s+have|preferred\s+skills)\s*:?\s*$",
        ], line):
            preferred = True
            continue

        if matches([
            r"^(?:required|minimum|basic)\s+qualifications?\s*:?\s*$",
            r"^requirements?\s*:?\s*$",
        ], line):
            preferred = False
            continue

        if preferred or matches(OPTIONAL, line):
            continue

        if matches([
            r"\bwithout\s+regard\s+to\b",
            r"\bregardless\s+of\b",
            r"\bequal\s+opportunity\s+employer\b",
        ], line):
            continue

        if matches(CITIZEN_PATTERNS, line):
            restrictions.add("US citizenship required")

        if matches(US_PERSON, line):
            restrictions.add("US-person status required")

        if matches(GREEN_CARD, line):
            restrictions.add(
                "Permanent residency or citizenship required"
            )

        if matches(CLEARANCE, line):
            can_obtain = matches(CAN_OBTAIN, line)
            required_now = matches(REQUIRED_NOW, line)

            if required_now or not can_obtain:
                restrictions.add(
                    "Existing security clearance required"
                )

        if matches(F1, line):
            restrictions.add("Explicit OPT/CPT/F-1 restriction")

        if matches([
            r"\b(?:contingent\s+(?:on|upon)|subject\s+to)\s+(?:a\s+)?contract\s+award\b(?!\s*:\s*no\b)"
        ], line):
            restrictions.add("Contract award contingent")

    return restrictions, positive


def inspect_job(job, company):
    reject = set()
    review = set()

    job_id = get_value(job.get("job_id"))
    title = get_value(job.get("title"))
    employer = get_value(job.get("employer_name"))
    description = get_value(job.get("description"))

    if job_id is None or not str(job_id).strip():
        review.add("Missing job ID")

    if not title or not employer or not description:
        review.add("Missing required information")

    location = check_location(job)

    if location == "OUTSIDE_US":
        reject.add("Outside US")

    elif location == "UNKNOWN":
        review.add("US location unverified")

    application = check_application(job)

    if application == "NOT_LISTED":
        reject.add("No listed application posting")

    elif application == "INVALID":
        reject.add("Invalid application URL")

    elif application == "UNKNOWN":
        review.add("Application status unverified")

    stale = get_value(job.get("stale"))
    currentness = get_value(job.get("currentness"))

    if stale is True:
        reject.add("Stale job")

    elif currentness not in (None, "current"):
        reject.add("Non-current job")

    employer_status = check_employer(company, employer)

    if employer_status == "UNRELATED":
        reject.add("Unrelated employer")

    elif employer_status == "UNVERIFIED":
        review.add("Employer identity unverified")

    posting_issue = check_posting(title, description)

    if posting_issue:
        reject.add(posting_issue)

    restrictions, positive = check_description(description)

    if reject:
        decision = "REJECT"

    elif review:
        decision = "REVIEW"

    else:
        decision = "KEEP"

    return decision, reject | review, restrictions, positive


# Select only configured companies and their newest snapshots.
def load_snapshots():
    configured = load_configured_companies()

    if not RAW_FOLDER.exists():
        raise FileNotFoundError(
            f"Headcount raw folder not found: {RAW_FOLDER}"
        )

    latest_files = {}
    historical_ignored = 0

    for path in RAW_FOLDER.glob("*/*.json"):
        match = re.fullmatch(
            r"(.+)_(\d{6})_(\d{6})\.json",
            path.name
        )

        if not match:
            continue

        key = company_key(match.group(1))

        if key not in configured:
            historical_ignored += 1
            continue

        timestamp = (
            path.parent.name,
            match.group(2),
            match.group(3)
        )

        if (
            key not in latest_files
            or timestamp > latest_files[key][0]
        ):
            latest_files[key] = (timestamp, path)

    missing = set(configured) - set(latest_files)

    if missing:
        names = [configured[key] for key in sorted(missing)]
        raise ValueError(
            f"No saved Headcount snapshot for: {', '.join(names)}"
        )

    snapshots = {}

    for key, company in sorted(configured.items()):
        _, path = latest_files[key]

        with path.open("r", encoding="utf-8") as f:
            data = json.load(f)

        if not isinstance(data, dict):
            raise ValueError(f"Invalid snapshot: {path}")

        actual_company = data.get("company_query")

        if company_key(actual_company) != key:
            raise ValueError(
                f"Company query does not match snapshot: {path}"
            )

        if data.get("complete") is not True:
            raise ValueError(
                f"Current Headcount snapshot is incomplete: {path}"
            )

        pages = data.get("pages")

        if not isinstance(pages, list) or not pages:
            raise ValueError(f"Invalid pages: {path}")

        jobs = []
        seen_ids = {}

        for page in pages:
            if not isinstance(page, dict):
                raise ValueError(f"Invalid page: {path}")

            records = page.get("data")

            if not isinstance(records, list):
                raise ValueError(
                    f"Invalid job list: {path}"
                )

            for job in records:
                if not isinstance(job, dict):
                    raise ValueError(
                        f"Invalid job record: {path}"
                    )

                job_id = get_value(job.get("job_id"))

                if (
                    job_id is None
                    or isinstance(job_id, bool)
                    or not str(job_id).strip()
                ):
                    raise ValueError(
                        f"Missing job ID: {path}"
                    )

                job_key = str(job_id).strip()

                if job_key in seen_ids:
                    if seen_ids[job_key] != job:
                        raise ValueError(
                            f"Conflicting job ID {job_key}: {path}"
                        )
                    continue

                seen_ids[job_key] = job
                jobs.append(job)

        snapshots[company] = jobs

    return snapshots, len(latest_files), historical_ignored


def choose_record(candidates):
    ranked = []

    for company, job in candidates:
        decision, _, _, _ = inspect_job(job, company)

        employer_match = (
            check_employer(
                company,
                get_value(job.get("employer_name"))
            ) == "MATCH"
        )

        postings = get_value(job.get("postings")) or []
        posting_count = len(postings) if isinstance(postings, list) else 0

        rank = {"KEEP": 2, "REVIEW": 1, "REJECT": 0}[decision]

        stable_json = json.dumps(
            job,
            sort_keys=True,
            ensure_ascii=False
        )

        ranked.append((
            -rank,
            -int(employer_match),
            -posting_count,
            company.casefold(),
            stable_json,
            company,
            job
        ))

    ranked.sort(key=lambda item: item[:5])

    return ranked[0][5], ranked[0][6]


def inspect():
    snapshots, files_read, historical_ignored = load_snapshots()

    grouped = defaultdict(list)
    snapshot_counts = {}
    total_records = 0

    for company, jobs in sorted(snapshots.items()):
        snapshot_counts[company] = len(jobs)
        total_records += len(jobs)

        for job in jobs:
            job_id = str(
                get_value(job.get("job_id"))
            ).strip()

            grouped[job_id].append((company, job))

    for job_id, candidates in grouped.items():
        employer_names = {
            clean_company(job.get("employer_name"))
            for _, job in candidates
            if clean_company(job.get("employer_name"))
        }

        if len(employer_names) > 1:
            raise ValueError(
                f"Conflicting employers for job {job_id}: "
                f"{sorted(employer_names)}"
            )

    duplicate_records = total_records - len(grouped)

    totals = Counter()
    employers = defaultdict(Counter)
    rejection_reasons = Counter()
    review_reasons = Counter()
    restriction_counts = Counter()

    accepted_jobs = []
    review_jobs = []
    positive_count = 0

    for job_id in sorted(grouped):
        company, job = choose_record(grouped[job_id])

        decision, reasons, restrictions, positive = inspect_job(
            job, company
        )

        totals[decision] += 1
        employers[company][decision] += 1
        restriction_counts.update(restrictions)
        positive_count += int(positive)

        if decision == "KEEP":
            accepted_jobs.append(job)

        elif decision == "REVIEW":
            review_reasons.update(reasons)

            review_jobs.append({
                "company": company,
                "employer": get_value(job.get("employer_name")),
                "title": get_value(job.get("title")),
                "job_id": get_value(job.get("job_id")),
                "reasons": sorted(reasons)
            })

        else:
            rejection_reasons.update(reasons)

    unique_jobs = len(grouped)
    classified = sum(totals.values())

    print("\nHEADCOUNT EXTRACTION DATA")
    print("=" * 60)

    for company, count in sorted(snapshot_counts.items()):
        print(f"{company}: {count} jobs; complete=True")

    print("\nHEADCOUNT INSPECTION RESULTS")
    print("=" * 60)
    print(f"Files inspected: {files_read}")
    print(f"Historical files ignored: {historical_ignored}")
    print(f"Jobs extracted from snapshots: {total_records}")
    print(f"Unique Headcount job IDs: {unique_jobs}")
    print(f"Duplicate records skipped: {duplicate_records}")
    print("Files with errors: 0")

    print("\nFINAL DECISIONS")
    print("-" * 60)
    print(f"KEEPING FOR TRANSFORMATION: {totals['KEEP']}")
    print(f"REJECTED: {totals['REJECT']}")
    print(f"NEEDS REVIEW: {totals['REVIEW']}")

    print("\nREJECTION REASONS (CAN OVERLAP)")
    print("-" * 60)

    for reason, count in rejection_reasons.most_common():
        print(f"{reason}: {count}")

    print("\nREVIEW REASONS (CAN OVERLAP)")
    print("-" * 60)

    for reason, count in review_reasons.most_common():
        print(f"{reason}: {count}")

    print("\nWORK AUTHORIZATION AND OTHER RESTRICTIONS")
    print("-" * 60)

    for reason, count in restriction_counts.most_common():
        print(f"{reason}: {count}")

    print(f"Positive OPT/CPT mentions: {positive_count}")

    print("\nBY EMPLOYER")
    print("-" * 60)

    for company, counts in sorted(employers.items()):
        total = sum(counts.values())

        print(
            f"{company:<22}"
            f"Total: {total:<7}"
            f"Keeping: {counts['KEEP']:<7}"
            f"Rejected: {counts['REJECT']:<7}"
            f"Review: {counts['REVIEW']}"
        )

    valid = (
        classified == unique_jobs
        and total_records == unique_jobs + duplicate_records
        and len(accepted_jobs) == totals["KEEP"]
        and len(review_jobs) == totals["REVIEW"]
    )

    print("\nDATA VALIDATION")
    print("-" * 60)
    print(f"All jobs classified: {'YES' if valid else 'NO'}")
    print(f"Jobs needing review: {len(review_jobs)}")
    print(f"Accepted jobs returned: {len(accepted_jobs)}")

    if not valid:
        raise ValueError("Headcount inspection validation failed")

    print("\nINSPECTION COMPLETED")
    print("=" * 60)

    return accepted_jobs, review_jobs


if __name__ == "__main__":
    inspect()
