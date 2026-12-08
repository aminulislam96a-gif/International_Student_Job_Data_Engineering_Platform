
import json
import re
from pathlib import Path
from collections import Counter, defaultdict
from html import unescape
from urllib.parse import urlparse


ROOT = Path(__file__).resolve().parents[1]
RAW_FOLDER = ROOT / "data" / "raw" / "lever"


US_NAMES = {
    "US", "USA", "UNITED STATES",
    "UNITED STATES OF AMERICA"
}

US_STATES = {
    "alabama", "alaska", "arizona", "arkansas",
    "california", "colorado", "connecticut", "delaware",
    "florida", "hawaii", "idaho", "illinois",
    "indiana", "iowa", "kansas", "kentucky",
    "louisiana", "maine", "maryland", "massachusetts",
    "michigan", "minnesota", "mississippi", "missouri",
    "montana", "nebraska", "nevada", "new hampshire",
    "new jersey", "new mexico", "new york",
    "north carolina", "north dakota", "ohio",
    "oklahoma", "oregon", "pennsylvania",
    "rhode island", "south carolina", "south dakota",
    "tennessee", "texas", "utah", "vermont",
    "virginia", "west virginia", "wisconsin",
    "wyoming", "district of columbia"
}

US_CODES = {
    "AL", "AK", "AZ", "AR", "CA", "CO", "CT",
    "DE", "FL", "GA", "HI", "ID", "IL", "IN",
    "IA", "KS", "KY", "LA", "ME", "MD", "MA",
    "MI", "MN", "MS", "MO", "MT", "NE", "NV",
    "NH", "NJ", "NM", "NY", "NC", "ND", "OH",
    "OK", "OR", "PA", "RI", "SC", "SD", "TN",
    "TX", "UT", "VT", "VA", "WA", "WV", "WI",
    "WY", "DC"
}

FOREIGN_COUNTRIES = {
    "canada", "united kingdom", "uk", "india",
    "singapore", "poland", "portugal", "spain",
    "france", "germany", "netherlands", "finland",
    "sweden", "norway", "denmark", "australia",
    "new zealand", "japan", "south korea",
    "philippines", "mexico", "brazil", "colombia",
    "argentina", "united arab emirates", "uae",
    "ireland", "italy", "switzerland", "belgium",
    "austria", "israel", "taiwan", "hong kong",
    "south africa", "bangladesh", "pakistan",
    "vietnam", "thailand", "malaysia", "indonesia",
    "turkey", "turkiye", "romania", "czechia",
    "czech republic", "ukraine", "egypt",
    "nigeria", "kenya", "chile", "peru"
}

FOREIGN_CITIES = {
    "london", "lisbon", "helsinki", "dubai",
    "tokyo", "seoul", "sydney", "melbourne",
    "amsterdam", "bengaluru", "bangalore",
    "mexico city", "manila"
}

CITIZEN = [
    r"\b(?:u\.?s\.?|united states)\s+citizenship\s+(?:is\s+)?(?:required|mandatory|only)\b",
    r"\b(?:must\s+be|required\s+to\s+be)\s+(?:a\s+|an\s+|current\s+)?(?:u\.?s\.?|united states)\s+citizen\b",
    r"\b(?:u\.?s\.?|united states)\s+citizens?\s+only\b",
    r"\bonly\s+(?:u\.?s\.?|united states)\s+citizens\b",
    r"\b(?:requires?|requiring)\b.{0,50}\b(?:u\.?s\.?|united states)\s+citizenship\b"
]

US_PERSON = [
    r"\bmust\s+be\s+(?:a\s+)?u\.?s\.?\s+person\b",
    r"\bu\.?s\.?\s+person\s+status\s+(?:is\s+)?required\b",
    r"\bu\.?s\.?\s+persons?\s+only\b"
]

GREEN_CARD = [
    r"\b(?:must|required|requires?|need)\b.{0,90}\b(?:green\s*card|permanent\s+residen(?:t|cy))\b",
    r"\b(?:green\s*card|permanent\s+residen(?:t|cy))\b.{0,60}\b(?:required|mandatory|only)\b",
    r"\b(?:citizens?|permanent\s+residents?|green\s*card\s+holders?)\s+only\b"
]

CLEARANCE = [
    r"\b(?:must|shall)\s+(?:already\s+)?(?:have|hold|possess|maintain)\b.{0,80}\b(?:security\s+)?clearance\b",
    r"\b(?:currently\s+hold|currently\s+possess)\b.{0,80}\bclearance\b",
    r"\b(?:active|current|existing)\b.{0,55}\b(?:security\s+)?clearance\b",
    r"\b(?:secret|top[ -]?secret|ts\s*/\s*sci)\b.{0,35}\bclearance\b.{0,40}\b(?:required|mandatory|at\s+time\s+of\s+hire)\b"
]

CAN_OBTAIN = [
    r"\b(?:eligible|eligibility|ability|able|willing)\s+to\s+obtain\b",
    r"\bcan\s+obtain\b",
    r"\bcapable\s+of\s+obtaining\b",
    r"\bability\s+to\s+(?:get|secure|possess)\b"
]

REQUIRED_NOW = [
    r"\b(?:must\s+currently\s+hold|must\s+already\s+possess)\b",
    r"\b(?:active|current|existing)\b.{0,65}\bclearance\b.{0,60}\b(?:required|mandatory)\b",
    r"\bclearance\b.{0,50}\b(?:at\s+time\s+of\s+hire|prior\s+to\s+start)\b"
]

F1 = [
    r"\b(?:cannot|can\s*not|will\s*not|do\s*not|does\s*not|not\s+able\s+to)\b.{0,100}\b(?:hire|employ|accept|consider|support)\b.{0,100}\b(?:opt|cpt|f\s*-?\s*1)\b",
    r"\b(?:opt|cpt|f\s*-?\s*1|stem\s*opt)\b.{0,90}\b(?:not\s+eligible|not\s+accepted|not\s+supported|ineligible|not\s+considered)\b",
    r"\b(?:no|not\s+accepting)\s+(?:cpt|opt|f\s*-?\s*1)\b"
]

POSITIVE = [
    r"\b(?:cpt|pre[ -]?opt|stem\s*opt|opt)\b.{0,55}\b(?:welcome|accepted|eligible|invited|encouraged|may\s+apply)\b"
]

OPTIONAL = [
    r"\bpreferred\b",
    r"\bdesired\b",
    r"\ba\s+plus\b",
    r"\bnice\s+to\s+have\b"
]


def matches(patterns, text):
    return any(
        re.search(pattern, str(text or ""), re.IGNORECASE)
        for pattern in patterns
    )


def plain(text):
    text = re.sub(
        r"<\s*(?:br|/p|/li|/div|/h[1-6])\b[^>]*>",
        "\n",
        str(text or ""),
        flags=re.IGNORECASE
    )

    text = re.sub(r"<[^>]+>", " ", text)
    return unescape(text).replace("\xa0", " ")


def description_lines(job):
    parts = [
        job.get("openingPlain"),
        job.get("descriptionPlain"),
        job.get("additionalPlain")
    ]

    if not job.get("descriptionPlain"):
        parts.append(job.get("description"))

    if not job.get("additionalPlain"):
        parts.append(job.get("additional"))

    for block in parts:
        for line in plain(block).splitlines():
            line = " ".join(line.split())

            if line:
                yield line, False

    for section in job.get("lists") or []:
        if not isinstance(section, dict):
            continue

        heading = str(section.get("text") or "")

        preferred = matches(OPTIONAL, heading) or matches(
            [r"\bbonus\b"], heading
        )

        for line in plain(section.get("content")).splitlines():
            line = " ".join(line.split())

            if line:
                yield line, preferred


def employer_slug(job):
    url = job.get("hostedUrl") or job.get("applyUrl")
    parsed = urlparse(str(url or ""))
    parts = parsed.path.strip("/").split("/")

    if parsed.hostname == "jobs.lever.co" and parts[0]:
        return parts[0].lower()

    return None


def check_employer(job, board):
    found = set()

    for field in ("hostedUrl", "applyUrl"):
        url = job.get(field)

        if not url:
            continue

        parsed = urlparse(str(url))
        parts = parsed.path.strip("/").split("/")

        if parsed.hostname != "jobs.lever.co" or not parts[0]:
            return "UNVERIFIED"

        found.add(parts[0].lower())

    return "MATCH" if found == {board.lower()} else "UNVERIFIED"


def get_locations(job):
    locations = []

    categories = job.get("categories") or {}

    if isinstance(categories, dict):
        location = categories.get("location")

        if location:
            locations.append(str(location))

        all_locations = categories.get("allLocations")

        if isinstance(all_locations, list):
            locations.extend(
                str(item) for item in all_locations if item
            )

    if job.get("location"):
        locations.append(str(job["location"]))

    return list(dict.fromkeys(locations))


def contains_place(text, places):
    return any(
        re.search(
            rf"(?<![a-z]){re.escape(place)}(?![a-z])",
            text,
            re.IGNORECASE
        )
        for place in places
    )


def classify_location(text):
    text = str(text or "").strip()

    if not text:
        return "UNKNOWN"

    lower = text.casefold()

    # Check explicit foreign countries first.
    if contains_place(lower, FOREIGN_COUNTRIES):
        return "OUTSIDE_US"

    if matches([
        r"\b(?:United States|USA|U\.S\.)\b",
        r"\bWashington\s*,?\s*D\.?C\.?\b"
    ], text):
        return "US"

    for match in re.finditer(r",\s*([A-Za-z]{2})\b", text):
        if match.group(1).upper() in US_CODES:
            return "US"

    # Check whole state names, not substrings.
    for part in re.split(r"[,;|\n]", lower):
        part = part.strip(" .")

        if part in US_STATES:
            return "US"

    if contains_place(lower, FOREIGN_CITIES):
        return "OUTSIDE_US"

    return "UNKNOWN"


def check_location(job):
    country = str(job.get("country") or "").strip().upper()

    # The country field is not a state field.
    if country in US_NAMES:
        return "US"

    if country:
        if len(country) == 2 and country.isalpha():
            return "OUTSIDE_US"

        if contains_place(country.casefold(), FOREIGN_COUNTRIES):
            return "OUTSIDE_US"

        return "UNKNOWN"

    locations = get_locations(job)

    results = [
        classify_location(location)
        for location in locations
    ]

    if "US" in results:
        return "US"

    if not results or "UNKNOWN" in results:
        return "UNKNOWN"

    if all(result == "OUTSIDE_US" for result in results):
        return "OUTSIDE_US"

    return "UNKNOWN"


def check_application(job):
    job_id = str(job.get("id") or "").strip()

    if not job_id:
        return "INVALID"

    if not (job.get("applyUrl") or job.get("hostedUrl")):
        return "INVALID"

    for field in ("hostedUrl", "applyUrl"):
        url = job.get(field)

        if not url:
            continue

        if not isinstance(url, str):
            return "INVALID"

        parsed = urlparse(url)
        parts = parsed.path.strip("/").split("/")

        if parsed.scheme not in ("http", "https"):
            return "INVALID"

        if parsed.hostname != "jobs.lever.co":
            return "UNVERIFIED"

        if len(parts) < 2 or parts[1] != job_id:
            return "UNVERIFIED"

    return "VALID"


def check_description(job):
    restrictions = set()
    positive = False

    for line, preferred in description_lines(job):
        if matches(POSITIVE, line):
            positive = True

        optional = preferred or matches(OPTIONAL, line)

        eeo = matches([
            r"\bwithout\s+regard\s+to\b",
            r"\bregardless\s+of\b",
            r"\bequal\s+opportunity\s+employer\b"
        ], line)

        if not optional and not eeo:
            if matches(CITIZEN, line):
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


def check_posting(job):
    title = str(job.get("text") or "")

    if matches([
        r"\btalent\s+(?:pool|network|community)\b",
        r"\bgeneral\s+application\b",
        r"\bconfidential\s+requisition\b",
        r"\bfuture\s+opportunities\b"
    ], title):
        return "Not a specific job opening"

    return None


def inspect_job(job, board):
    reject_reasons = set()
    review_reasons = set()

    if not job.get("id"):
        review_reasons.add("Missing job ID")

    if not job.get("text") or not any(description_lines(job)):
        review_reasons.add("Missing title or description")

    if check_employer(job, board) != "MATCH":
        review_reasons.add("Employer source unverified")

    location = check_location(job)

    if location == "OUTSIDE_US":
        reject_reasons.add("Outside US")

    elif location == "UNKNOWN":
        review_reasons.add("US location unverified")

    application = check_application(job)

    if application == "INVALID":
        reject_reasons.add("Missing or invalid application URL")

    elif application == "UNVERIFIED":
        review_reasons.add("Application URL unverified")

    posting_issue = check_posting(job)

    if posting_issue:
        reject_reasons.add(posting_issue)

    restrictions, positive = check_description(job)

    if reject_reasons:
        decision = "REJECT"

    elif review_reasons:
        decision = "REVIEW"

    else:
        decision = "KEEP"

    return (
        decision,
        reject_reasons | review_reasons,
        restrictions,
        positive
    )


def read_snapshot(path):
    with path.open("r", encoding="utf-8") as f:
        data = json.load(f)

    if isinstance(data, dict) and "source_payload" in data:
        data = data["source_payload"]

    if isinstance(data, list):
        jobs = data

    elif isinstance(data, dict) and isinstance(data.get("data"), list):
        jobs = data["data"]

    elif isinstance(data, dict) and isinstance(data.get("jobs"), list):
        jobs = data["jobs"]

    else:
        raise ValueError(f"Invalid Lever snapshot: {path}")

    seen = set()

    for job in jobs:
        if not isinstance(job, dict):
            raise ValueError(f"Invalid job record: {path}")

        job_id = job.get("id")

        if (
            job_id is None
            or isinstance(job_id, bool)
            or not str(job_id).strip()
        ):
            raise ValueError(f"Missing job ID: {path}")

        job_id = str(job_id).strip()

        if job_id in seen:
            raise ValueError(
                f"Repeated job ID {job_id}: {path}"
            )

        seen.add(job_id)

    return jobs


def load_jobs():
    if not RAW_FOLDER.exists():
        raise FileNotFoundError(
            f"Lever raw folder not found: {RAW_FOLDER}"
        )

    latest_files = {}

    for path in RAW_FOLDER.glob("*/*.json"):
        match = re.fullmatch(
            r"(.+)_(\d{6})_(\d{6})\.json",
            path.name
        )

        if not match:
            continue

        board = match.group(1).lower()

        timestamp = (
            path.parent.name,
            match.group(2),
            match.group(3)
        )

        if (
            board not in latest_files
            or timestamp > latest_files[board][0]
        ):
            latest_files[board] = (timestamp, path)

    if not latest_files:
        raise ValueError("No Lever snapshots found")

    jobs = []
    duplicates = 0
    seen = set()

    for board, (_, path) in sorted(latest_files.items()):
        records = read_snapshot(path)

        for job in records:
            job_id = str(job["id"]).strip()
            key = (board, job_id)

            if key in seen:
                duplicates += 1
                continue

            seen.add(key)
            jobs.append((board, job))

    return jobs, len(latest_files), duplicates


def inspect():
    jobs, files_read, duplicates = load_jobs()

    totals = Counter()
    employers = defaultdict(Counter)
    rejection_reasons = Counter()
    review_reasons = Counter()
    restriction_counts = Counter()

    accepted_jobs = []
    review_jobs = []
    positive_count = 0

    for board, job in jobs:
        decision, reasons, restrictions, positive = inspect_job(
            job, board
        )

        totals[decision] += 1
        employers[board][decision] += 1
        restriction_counts.update(restrictions)
        positive_count += int(positive)

        if decision == "KEEP":
            accepted_jobs.append(job)

        elif decision == "REVIEW":
            review_reasons.update(reasons)

            categories = job.get("categories") or {}

            review_jobs.append({
                "company": board,
                "employer": board,
                "title": job.get("text"),
                "job_id": job.get("id"),
                "country": job.get("country"),
                "location": (
                    categories.get("location")
                    if isinstance(categories, dict)
                    else job.get("location")
                ),
                "reasons": sorted(reasons)
            })

        else:
            rejection_reasons.update(reasons)

    total = len(jobs)
    classified = sum(totals.values())

    print("\nLEVER EXTRACTION DATA")
    print("=" * 60)

    for board, counts in sorted(employers.items()):
        print(f"{board}: {sum(counts.values())} jobs")

    print("\nLEVER INSPECTION RESULTS")
    print("=" * 60)
    print(f"Files inspected: {files_read}")
    print(f"Jobs inspected: {total}")
    print(f"Duplicate records skipped: {duplicates}")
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

    for board, counts in sorted(employers.items()):
        board_total = sum(counts.values())

        print(
            f"{board:<18} "
            f"Total: {board_total:<5} "
            f"Keeping: {counts['KEEP']:<5} "
            f"Rejected: {counts['REJECT']:<5} "
            f"Review: {counts['REVIEW']}"
        )

    print("\nDATA VALIDATION")
    print("-" * 60)

    valid_counts = classified == total

    print(
        f"All jobs classified: "
        f"{'YES' if valid_counts else 'NO'}"
    )
    print(f"Jobs needing review: {totals['REVIEW']}")
    print(f"Accepted jobs returned: {len(accepted_jobs)}")

    if not valid_counts:
        raise ValueError("Inspection counts do not match")

    if len(accepted_jobs) != totals["KEEP"]:
        raise ValueError("Accepted job count does not match")

    print("\nINSPECTION COMPLETED")
    print("=" * 60)

    return accepted_jobs, review_jobs


if __name__ == "__main__":
    inspect()
