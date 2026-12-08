
import json
import re
from pathlib import Path
from collections import Counter, defaultdict
from html import unescape
from urllib.parse import urlparse


ROOT = Path(__file__).resolve().parents[1]
RAW_FOLDER = ROOT / "data" / "raw" / "greenhouse"


US_STATES = {
    "alabama", "alaska", "arizona", "arkansas", "california",
    "colorado", "connecticut", "delaware", "florida", "georgia",
    "hawaii", "idaho", "illinois", "indiana", "iowa", "kansas",
    "kentucky", "louisiana", "maine", "maryland", "massachusetts",
    "michigan", "minnesota", "mississippi", "missouri", "montana",
    "nebraska", "nevada", "new hampshire", "new jersey",
    "new mexico", "new york", "north carolina", "north dakota",
    "ohio", "oklahoma", "oregon", "pennsylvania", "rhode island",
    "south carolina", "south dakota", "tennessee", "texas",
    "utah", "vermont", "virginia", "washington", "west virginia",
    "wisconsin", "wyoming", "district of columbia"
}

US_CODES = {
    "AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "FL",
    "GA", "HI", "ID", "IL", "IN", "IA", "KS", "KY", "LA",
    "ME", "MD", "MA", "MI", "MN", "MS", "MO", "MT", "NE",
    "NV", "NH", "NJ", "NM", "NY", "NC", "ND", "OH", "OK",
    "OR", "PA", "RI", "SC", "SD", "TN", "TX", "UT", "VT",
    "VA", "WA", "WV", "WI", "WY", "DC"
}

US_CITIES = {
    "albuquerque", "atlanta", "austin", "baltimore",
    "bangor", "beaumont", "bethesda", "boise", "boston",
    "buffalo", "charlotte", "chicago", "cleveland",
    "colorado springs", "columbus", "corpus christi",
    "dallas", "davenport", "denver", "des moines",
    "detroit", "el segundo", "fayetteville",
    "fond du lac", "grand rapids", "greensboro",
    "harrisburg", "hartford", "houston", "huntsville",
    "indianapolis", "jacksonville", "knoxville",
    "lakeville", "little rock", "los angeles",
    "louisville", "macon", "mankato", "memphis",
    "midland-odessa", "minneapolis", "new orleans",
    "new york", "norfolk", "phoenix", "portland",
    "rensselaer", "richmond", "rockville",
    "sacramento", "san angelo", "san antonio",
    "san diego", "san francisco", "saint louis",
    "st louis", "seattle", "silver spring",
    "spokane", "sun prairie", "tampa", "temple",
    "toledo", "tyler", "tysons", "washington dc",
    "wilkes barre", "wilmington"
}

# These are recognized specifically after US TV station names.
STATION_CITIES = US_CITIES | {
    "columbia", "tampa bay", "grand rapids kalamazoo",
    "hampton roads", "little rock pine bluff"
}

FOREIGN_COUNTRIES = {
    "canada", "singapore", "finland", "uk",
    "united kingdom", "poland", "spain", "philippines",
    "mexico", "portugal", "australia", "japan",
    "india", "netherlands", "south korea",
    "united arab emirates", "uae", "germany",
    "france", "ireland", "italy", "brazil",
    "argentina", "colombia", "chile", "peru",
    "sweden", "norway", "denmark", "switzerland",
    "belgium", "austria", "new zealand",
    "israel", "taiwan", "hong kong",
    "indonesia", "malaysia", "thailand",
    "vietnam", "pakistan", "bangladesh",
    "south africa", "nigeria", "kenya",
    "egypt", "turkey", "turkiye", "romania",
    "czech republic", "czechia", "hungary",
    "ukraine", "greece", "serbia",
    "croatia", "estonia", "latvia",
    "lithuania", "slovakia", "slovenia",
    "luxembourg", "iceland"
}

# Known foreign city labels appearing in source data.
FOREIGN_CITIES = {
    "dubai", "helsinki", "london", "lisbon",
    "sydney", "tokyo", "seoul", "amsterdam",
    "mexico city", "bengaluru", "bangalore",
    "manila", "singapore"
}


CITIZEN = [
    r"\b(?:US|U\.S\.|United States)\s+citizenship\s+(?:is\s+)?(?:required|mandatory)\b",
    r"\b(?:must|need|required)\s+(?:to\s+)?be\s+(?:an?\s+)?(?:US|U\.S\.|United States)\s+citizen\b",
    r"\b(?:US|U\.S\.|United States)\s+citizens?\s+only\b",
    r"\bonly\s+(?:US|U\.S\.|United States)\s+citizens\b",
    r"\b(?:requires?|requiring)\b.{0,40}\b(?:US|U\.S\.|United States)\s+citizenship\b",
]

US_PERSON = [
    r"\bmust\s+be\s+(?:a\s+)?(?:US|U\.S\.)\s+person\b",
    r"\b(?:US|U\.S\.)\s+persons?\s+only\b",
    r"\b(?:US|U\.S\.)\s+person\s+status\s+(?:is\s+)?required\b",
]

GREEN_CARD = [
    r"\b(?:must|required|requires?|need)\b.{0,100}\b(?:green\s*card|permanent\s+residen(?:t|cy))\b",
    r"\b(?:green\s*card|permanent\s+residen(?:t|cy))\b.{0,65}\b(?:required|mandatory|only)\b",
    r"\b(?:citizens?|permanent\s+residents?|green\s*card\s+holders?)\s+only\b",
]

CLEARANCE = [
    r"\b(?:active|current|existing)\b.{0,55}\b(?:security\s+)?clearance\b",
    r"\b(?:must|shall)\s+(?:already\s+)?(?:have|hold|possess)\b.{0,85}\b(?:security\s+)?clearance\b",
    r"\b(?:secret|top[ -]?secret|ts\s*/\s*sci)\b.{0,35}\bclearance\b.{0,40}\b(?:required|mandatory|at\s+time\s+of\s+hire)\b",
    r"\brequired\s+(?:security\s+)?clearance\s*:\s*(?:secret|top[ -]?secret|ts\s*/\s*sci)\b",
]

CAN_OBTAIN = [
    r"\b(?:ability|eligibility|eligible|able|willing)\s+to\s+obtain\b",
    r"\bcan\s+obtain\b",
    r"\bcapable\s+of\s+obtaining\b",
    r"\b(?:ability|able)\s+to\s+possess\b",
]

REQUIRED_NOW = [
    r"\b(?:must\s+currently\s+hold|must\s+already\s+possess)\b",
    r"\b(?:active|current|existing)\b.{0,60}\bclearance\b.{0,50}\b(?:required|mandatory)\b",
    r"\bclearance\b.{0,45}\b(?:required\s+at\s+time\s+of\s+hire|prior\s+to\s+start)\b",
]

F1 = [
    r"\b(?:cannot|can\s*not|will\s*not|do\s*not|does\s*not|not\s+able\s+to)\b.{0,110}\b(?:hire|employ|accept|consider|support)\b.{0,120}\b(?:f\s*-?\s*1|stem\s*opt|opt|cpt)\b",
    r"\b(?:f\s*-?\s*1|stem\s*opt|opt|cpt)\b.{0,90}\b(?:not\s+eligible|not\s+accepted|not\s+supported|not\s+considered|ineligible|not\s+permitted)\b",
    r"\b(?:no|not\s+accepting)\s+(?:f\s*-?\s*1|opt|cpt)\b",
]

POSITIVE = [
    r"\b(?:cpt|pre[ -]?opt|opt)\b.{0,55}\b(?:welcome|accepted|eligible|invited|encouraged|may\s+apply)\b"
]

OPTIONAL = [
    r"\bpreferred\b",
    r"\bdesired\b",
    r"\bnice\s+to\s+have\b",
    r"\ba\s+plus\b",
]


def matches(patterns, text):
    return any(
        re.search(pattern, str(text or ""), re.IGNORECASE)
        for pattern in patterns
    )


def clean_text(value):
    text = unescape(str(value or ""))

    text = re.sub(
        r"<\s*(?:br|/p|/li|/div|/h[1-6]|/ul)\b[^>]*>",
        "\n",
        text,
        flags=re.IGNORECASE
    )

    text = re.sub(r"<[^>]+>", " ", text)
    text = unescape(text).replace("\xa0", " ")

    return "\n".join(
        " ".join(line.split())
        for line in text.splitlines()
        if line.strip()
    )


def employer_slug(job):
    parsed = urlparse(str(job.get("absolute_url") or ""))
    parts = parsed.path.strip("/").split("/")

    if (
        parsed.scheme in ("http", "https")
        and parsed.hostname in (
            "boards.greenhouse.io",
            "job-boards.greenhouse.io"
        )
        and len(parts) == 3
        and parts[1] == "jobs"
    ):
        return parts[0].lower()

    return None


def get_locations(job):
    locations = []
    location = job.get("location")

    if isinstance(location, dict):
        locations.append(location.get("name") or "")

    elif isinstance(location, str):
        locations.append(location)

    metadata = job.get("metadata") or []

    if isinstance(metadata, list):
        for item in metadata:
            if not isinstance(item, dict):
                continue

            name = str(item.get("name") or "").lower()

            if "location" not in name and "work country" not in name:
                continue

            value = item.get("value")

            if isinstance(value, list):
                locations.extend(str(v) for v in value if v)

            elif value:
                locations.append(str(value))

    return locations


def contains_place(text, places):
    for place in places:
        if re.search(
            rf"(?<![a-z]){re.escape(place)}(?![a-z])",
            text,
            re.IGNORECASE
        ):
            return True

    return False


def station_city(text):
    text = str(text or "").strip()

    # Examples:
    # WXIA WATL-TV Atlanta
    # KSDK-TV Saint Louis
    # WTLV WJXX-TV Jacksonville
    # KWES-TV Midland-Odessa
    match = re.fullmatch(
        r"(?:[WK][A-Z]{2,4}(?:-TV)?[\s-]+)+(.+)",
        text,
        flags=re.IGNORECASE
    )

    if not match:
        return False

    city = match.group(1).casefold().strip(" ,.")

    return city in STATION_CITIES


def classify_location(text):
    text = str(text or "").strip()

    if not text:
        return "UNKNOWN"

    lower = text.casefold()

    # Explicit foreign country takes priority within one location.
    if contains_place(lower, FOREIGN_COUNTRIES):
        return "OUTSIDE_US"

    # Explicit US country.
    if matches([
        r"\b(?:United States|USA|U\.S\.|US)\b",
        r"\bWashington\s*,?\s*D\.?C\.?\b",
    ], text):
        return "US"

    # US city with a state code, such as Arlington, VA.
    if re.search(
        r",\s*([A-Za-z]{2})\b",
        text
    ):
        for match in re.finditer(
            r",\s*([A-Za-z]{2})\b",
            text
        ):
            if match.group(1).upper() in US_CODES:
                return "US"

    # State code before a city, such as WI-Sun Prairie.
    state_match = re.match(
        r"^\s*([A-Za-z]{2})\s*[-–]\s*[A-Za-z]",
        text
    )

    if state_match and state_match.group(1).upper() in US_CODES:
        return "US"

    # State names must appear as complete location components.
    for part in re.split(r"[,;|\n]", lower):
        part = part.strip(" .")

        if part in US_STATES and part != "georgia":
            return "US"

    # Known US city names.
    for part in re.split(r"[,;|\n]", lower):
        part = part.strip(" .")

        if part in US_CITIES:
            return "US"

    if station_city(text):
        return "US"

    # A known foreign city without a country.
    if contains_place(lower, FOREIGN_CITIES):
        return "OUTSIDE_US"

    return "UNKNOWN"


def check_location(job):
    locations = get_locations(job)

    results = [
        classify_location(place)
        for place in locations
    ]

    # Multiple eligible locations may be listed.
    if "US" in results:
        return "US"

    # Unknown locations must not be assumed foreign.
    if "UNKNOWN" in results or not results:
        return "UNKNOWN"

    if all(result == "OUTSIDE_US" for result in results):
        return "OUTSIDE_US"

    return "UNKNOWN"


def check_application(job):
    url = job.get("absolute_url")

    if not isinstance(url, str):
        return "INVALID"

    parsed = urlparse(url)
    parts = parsed.path.strip("/").split("/")

    if parsed.scheme not in ("http", "https"):
        return "INVALID"

    if not parsed.hostname:
        return "INVALID"

    if employer_slug(job) is None:
        return "UNVERIFIED"

    if not job.get("id") or str(job["id"]) != parts[2]:
        return "UNVERIFIED"

    return "VALID"


def check_description(job):
    reasons = set()
    positive = False
    preferred = False

    for line in clean_text(job.get("content")).splitlines():
        if matches(POSITIVE, line):
            positive = True

        if matches([
            r"^(?:nice to have|preferred|bonus)(?: qualifications?| skills?)?:?$"
        ], line):
            preferred = True
            continue

        if matches([
            r"^(?:required|minimum|basic)(?: qualifications?| skills?)?:?$",
            r"^requirements?:?$"
        ], line):
            preferred = False
            continue

        optional = preferred or matches(OPTIONAL, line)

        eeo = matches([
            r"\bwithout\s+regard\s+to\b",
            r"\bregardless\s+of\b"
        ], line)

        if not optional and not eeo:
            if matches(CITIZEN, line):
                reasons.add("US citizenship required")

            if matches(US_PERSON, line):
                reasons.add("US-person status required")

            if matches(GREEN_CARD, line):
                reasons.add(
                    "Permanent residency or citizenship required"
                )

            if matches(CLEARANCE, line):
                can_obtain = matches(CAN_OBTAIN, line)
                required_now = matches(REQUIRED_NOW, line)

                if required_now or not can_obtain:
                    reasons.add(
                        "Existing security clearance required"
                    )

        if matches(F1, line):
            reasons.add("Explicit OPT/CPT/F-1 restriction")

        if matches([
            r"\b(?:position|job|role)\s+contingent\s+upon\s+contract\s+award\s*:\s*yes\b",
            r"\bcontingent\s+(?:on|upon)\s+(?:a\s+)?contract\s+award\b(?!\s*:\s*no\b)",
            r"\bsubject\s+to\s+(?:a\s+)?contract\s+award\b(?!\s*:\s*no\b)"
        ], line):
            reasons.add("Contract award contingent")

    return reasons, positive


def check_posting(job):
    title = str(job.get("title") or "")
    content = clean_text(job.get("content"))

    if matches([
        r"\btalent\s+(?:pool|pipeline|network|community)\b",
        r"\bgeneral\s+application\b",
        r"\bfuture\s+opportunities\b",
        r"\bconfidential\s+requisition\b"
    ], title):
        return "Not a specific job opening"

    if matches([
        r"\bnot\s+an\s+actual\s+(?:open\s+)?position\b",
        r"\bnot\s+an\s+actual\s+job\s+opening\b",
        r"\bnot\s+(?:a\s+)?current\s+job\s+opening\b",
        r"\bfor\s+administrative\s+purposes\s+only\b",
        r"\bopen\s+only\s+to\s+current\s+employees\b"
    ], content):
        return "Not a specific job opening"

    return None


def inspect_job(job, board):
    reject_reasons = set()
    review_reasons = set()

    if not job.get("id"):
        review_reasons.add("Missing job ID")

    if not job.get("company_name"):
        review_reasons.add("Missing employer name")

    if not job.get("title") or not clean_text(job.get("content")):
        review_reasons.add("Missing title or description")

    if employer_slug(job) != board:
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

    # Record restrictions without rejecting valid jobs solely for them.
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


def load_jobs():
    if not RAW_FOLDER.exists():
        raise FileNotFoundError(
            f"Greenhouse raw folder not found: {RAW_FOLDER}"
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
        raise ValueError("No Greenhouse snapshots found")

    jobs = []
    seen = set()
    duplicates = 0

    for board, (_, path) in sorted(latest_files.items()):
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)

        if isinstance(data, dict) and "source_payload" in data:
            data = data["source_payload"]

        if not isinstance(data, dict):
            raise ValueError(
                f"Invalid Greenhouse snapshot: {path}"
            )

        records = data.get("jobs")

        if not isinstance(records, list):
            raise ValueError(
                f"Missing jobs list: {path}"
            )

        board_ids = set()

        for job in records:
            if not isinstance(job, dict):
                raise ValueError(
                    f"Invalid job record: {path}"
                )

            job_id = job.get("id")

            if (
                job_id is None
                or isinstance(job_id, bool)
                or not str(job_id).strip()
            ):
                raise ValueError(
                    f"Missing job ID: {path}"
                )

            job_id = str(job_id).strip()

            if job_id in board_ids:
                raise ValueError(
                    f"Repeated job ID {job_id}: {path}"
                )

            board_ids.add(job_id)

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

            review_jobs.append({
                "company": board,
                "employer": job.get("company_name"),
                "title": job.get("title"),
                "job_id": job.get("id"),
                "location": get_locations(job),
                "reasons": sorted(reasons)
            })

        else:
            rejection_reasons.update(reasons)

    total = len(jobs)
    classified = sum(totals.values())
    valid_counts = classified == total

    print("\nGREENHOUSE EXTRACTION DATA")
    print("=" * 60)

    for board in sorted(employers):
        counts = employers[board]
        board_total = sum(counts.values())
        print(f"{board}: {board_total} jobs")

    print("\nGREENHOUSE INSPECTION RESULTS")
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

    if rejection_reasons:
        for reason, count in rejection_reasons.most_common():
            print(f"{reason}: {count}")
    else:
        print("None")

    print("\nREVIEW REASONS (CAN OVERLAP)")
    print("-" * 60)

    if review_reasons:
        for reason, count in review_reasons.most_common():
            print(f"{reason}: {count}")
    else:
        print("None")

    print("\nWORK AUTHORIZATION AND OTHER RESTRICTIONS")
    print("-" * 60)

    if restriction_counts:
        for reason, count in restriction_counts.most_common():
            print(f"{reason}: {count}")
    else:
        print("None")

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
