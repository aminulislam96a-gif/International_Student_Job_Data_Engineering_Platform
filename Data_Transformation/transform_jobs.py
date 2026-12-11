import json
import re
import html
import io

from pathlib import Path
from collections import Counter
from contextlib import redirect_stdout
from datetime import datetime, timezone
from urllib.parse import urlsplit, urlparse

from transform_job_titles import (
    load_reference,
    transform_job_titles,
    validate_titles,
    test_examples,
    HISTORY_FILE,
    ALIAS_FILE,
)

from transform_work_authorization import (
    classify_job,
    collect_text,
    AUTH_FIELDS,
    test_known_statements,
)


ROOT = Path(__file__).resolve().parents[1]

JOBS_FILE = ROOT / "data/processed/deduplicated_jobs.json"
AVAILABILITY_FILE = ROOT / "data/processed/job_availability.json"


# Data prepared for PostgreSQL
STAGING_COLUMNS = {
    "company_dim": [
        "company_key",
        "company_name",
        "company_url",
    ],
    "job_postings_fact": [
        "job_record_key",
        "company_key",
        "job_title",
        "job_title_short",
        "job_description",
        "job_url",
        "job_posted_date",
        "job_locations",
        "work_from_home",
        "employment_type",
        "salary_year_avg",
        "salary_hour_avg",
        "job_status",
        "last_checked_at",
        "job_first_seen_at",
        "job_updated_at",
    ],
    "skills_dim": [
        "skill_key",
        "skill_name",
        "skill_type",
    ],
    "skills_job_dim": [
        "job_record_key",
        "skill_key",
    ],
    "job_authorization": [
        "job_record_key",
        "opt_status",
        "cpt_status",
        "stem_opt_status",
        "h1b_sponsorship",
        "visa_sponsorship",
        "employer_everify",
    ],
    "job_source_postings": [
        "job_record_key",
        "source",
        "source_board",
        "source_job_id",
        "posting_url",
    ],
}


def get_value(value):
    if isinstance(value, dict):
        if value.get("state") not in (None, "known", "derived"):
            return None

        return value.get("value")

    return value


def clean_text(value):
    value = get_value(value)

    if not isinstance(value, str):
        return ""

    for _ in range(3):
        decoded = html.unescape(value)

        if decoded == value:
            break

        value = decoded

    value = re.sub(
        r"</?(?:p|div|li|br|ul|ol|h[1-6])\b[^>]*>",
        ". ",
        value,
        flags=re.I,
    )

    value = re.sub(r"<[^>]+>", " ", value)

    return " ".join(value.split()).strip()


def clean_date(value, date_only=False):
    value = get_value(value)

    if value is None or isinstance(value, bool):
        return None

    try:
        if isinstance(value, (int, float)):
            if abs(value) > 10**11:
                value /= 1000

            date = datetime.fromtimestamp(
                value,
                timezone.utc,
            )

        elif isinstance(value, str):
            value = value.strip()

            if not value:
                return None

            if value.isdigit():
                return clean_date(int(value), date_only)

            date = datetime.fromisoformat(
                value.replace("Z", "+00:00")
            )

        else:
            return None

        if date_only:
            return date.date().isoformat()

        if date.tzinfo is None:
            return None

        return date.astimezone(timezone.utc).isoformat()

    except (ValueError, TypeError, OverflowError, OSError):
        return None


def get_source_records(record):
    sources = record.get("source_records")

    if isinstance(sources, list) and sources:
        return sources

    return [record]


def get_headcount_postings(record):
    postings = record.get("all_source_postings")

    if isinstance(postings, list) and postings:
        return postings

    results = []
    seen = set()

    for source in get_source_records(record):
        if not isinstance(source, dict):
            continue

        if source.get("source") != "headcount":
            continue

        job = source.get("job") or {}

        for posting in job.get("postings") or []:
            if not isinstance(posting, dict):
                continue

            key = (
                str(get_value(posting.get("source"))),
                str(get_value(posting.get("source_posting_id"))),
                str(get_value(posting.get("posting_url"))),
            )

            if key not in seen:
                seen.add(key)
                results.append(posting)

    return results


# Job titles
def get_job_title(record):
    job = record.get("job") or {}

    title = get_value(job.get("title"))

    if not isinstance(title, str) or not title.strip():
        title = get_value(job.get("text"))

    if not isinstance(title, str) or not title.strip():
        title = get_value(record.get("title"))

    return title if isinstance(title, str) else None


def clean_job_title(record):
    title = get_job_title(record)

    if not title:
        return None

    title = html.unescape(html.unescape(title))
    title = re.sub(r"<[^>]+>", " ", title)
    title = re.sub(r"[\u200b-\u200d\ufeff]", "", title)
    title = re.sub(r"[\U0001F300-\U0001FAFF]", "", title)
    title = re.sub(r"\s*\|\s*", " - ", title)
    title = re.sub(r"\s+,", ",", title)
    title = re.sub(r",(?=\S)", ", ", title)
    title = re.sub(r"\s+[-–—]\s+", " - ", title)

    return " ".join(title.split()).strip(" *•★") or None


# Company information
def clean_company_name(record):
    job = record.get("job") or {}

    company = (
        job.get("company")
        or job.get("employer_name")
        or job.get("company_name")
        or record.get("company")
        or record.get("employer")
    )

    if isinstance(company, dict):
        company = company.get("name") or company.get("value")

    if not isinstance(company, str):
        return None

    company = " ".join(html.unescape(company).split()).strip()

    if company.lower().replace(".", " ") == "alarm com":
        return "Alarm.com"

    return company or None


BLOCKED_COMPANY_DOMAINS = {
    "greenhouse.io",
    "lever.co",
    "ashbyhq.com",
    "headcount.com",
    "linkedin.com",
    "indeed.com",
    "glassdoor.com",
    "ziprecruiter.com",
    "workdayjobs.com",
    "myworkdayjobs.com",
}


def clean_company_url(value):
    value = get_value(value)

    if not isinstance(value, str):
        return None

    url = html.unescape(value).strip()

    if not url:
        return None

    if not re.match(r"^https?://", url, re.I):
        if "://" in url:
            return None

        url = "https://" + url

    try:
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower().rstrip(".")

    except ValueError:
        return None

    if (
        parsed.scheme.lower() not in ("http", "https")
        or "." not in host
        or not re.fullmatch(r"[a-z0-9.-]+", host)
    ):
        return None

    if any(
        host == domain or host.endswith("." + domain)
        for domain in BLOCKED_COMPANY_DOMAINS
    ):
        return None

    return url


def get_company_url(record):
    job = record.get("job") or {}

    fields = (
        "company_url",
        "company_website",
        "company_website_url",
        "website",
        "website_url",
        "employer_url",
        "employer_website",
        "homepage",
        "homepage_url",
    )

    objects = [
        record,
        job,
        record.get("company"),
        record.get("employer"),
        job.get("company"),
        job.get("employer"),
    ]

    for obj in objects:
        if not isinstance(obj, dict):
            continue

        for field in fields:
            url = clean_company_url(obj.get(field))

            if url:
                return url

    return None


# Job descriptions
def get_job_description(record):
    job = record.get("job") or {}
    source = str(record.get("source") or "").lower()

    fields = {
        "greenhouse": ["content", "description"],
        "lever": [
            "descriptionPlain",
            "description",
            "openingPlain",
        ],
        "ashby": [
            "descriptionPlain",
            "descriptionHtml",
            "description",
        ],
        "headcount": [
            "description",
            "description_text",
            "description_html",
        ],
    }

    for field in fields.get(source, []) + [
        "description",
        "content",
    ]:
        value = get_value(job.get(field))

        if isinstance(value, str) and value.strip():
            return value

    return None


def clean_job_description(record):
    description = get_job_description(record)

    if not description:
        return None

    description = html.unescape(description)

    description = re.sub(
        r"<(script|style)\b[^>]*>.*?</\1>",
        " ",
        description,
        flags=re.I | re.S,
    )

    description = re.sub(
        r"<br\s*/?>|</(?:p|div|li|h[1-6])>",
        "\n",
        description,
        flags=re.I,
    )

    description = re.sub(r"<[^>]+>", " ", description)

    description = re.sub(
        r"\[([^\]]+)\]\((https?://[^)]+)\)",
        r"\1",
        description,
    )

    description = re.sub(
        r"(?m)^\s{0,3}#{1,6}\s+",
        "",
        description,
    )

    description = re.sub(
        r"(?m)^\s*[-*+]\s+",
        "- ",
        description,
    )

    description = re.sub(
        r"(?m)^\s*\d+\.\s+",
        "",
        description,
    )

    description = re.sub(r"(?m)^\s*>\s?", "", description)
    description = re.sub(r"(\*\*|__)(.*?)\1", r"\2", description)

    description = re.sub(
        r"(?<!\w)([*_])([^*_\n]+)\1(?!\w)",
        r"\2",
        description,
    )

    description = description.replace("`", "")
    description = re.sub(r"[ \t]+", " ", description)
    description = re.sub(r" *\n *", "\n", description)
    description = re.sub(r"\n{3,}", "\n\n", description)

    return description.strip() or None


# Job URLs
def clean_job_url(value):
    value = get_value(value)

    if not isinstance(value, str):
        return None

    value = html.unescape(value).strip()

    try:
        parsed = urlsplit(value)

    except ValueError:
        return None

    if parsed.scheme not in ("https", "http") or not parsed.hostname:
        return None

    return value


def url_priority(url):
    host = (urlsplit(url).hostname or "").lower()

    if host in (
        "job-boards.greenhouse.io",
        "boards.greenhouse.io",
        "jobs.lever.co",
        "jobs.ashbyhq.com",
    ):
        return 0

    if "myworkdayjobs.com" in host:
        return 1

    return 2


def get_job_url(record):
    job = record.get("job") or {}
    source = str(record.get("source") or "").lower()

    options = []

    if source == "headcount":
        for posting in get_headcount_postings(record):
            status = posting.get("posting_status")
            rank = 0 if status == "listed" else 1

            for field in ("posting_url", "application_url"):
                url = clean_job_url(posting.get(field))

                if url:
                    options.append((rank, url_priority(url), url))

    else:
        for field in (
            "absolute_url",
            "hostedUrl",
            "jobUrl",
            "job_url",
            "applyUrl",
            "url",
        ):
            url = clean_job_url(
                job.get(field) or record.get(field)
            )

            if url:
                options.append((0, url_priority(url), url))

    return min(options)[2] if options else None


# Job dates
def clean_job_posted_date(record, selected_url=None):
    job = record.get("job") or {}
    source = str(record.get("source") or "").lower()

    if source == "headcount":
        postings = get_headcount_postings(record)

        for posting in postings:
            urls = [
                clean_job_url(posting.get("posting_url")),
                clean_job_url(posting.get("application_url")),
            ]

            if selected_url in urls:
                date = clean_date(
                    posting.get("source_posted_at"),
                    True,
                )

                if date:
                    return date

        for posting in postings:
            if posting.get("posting_status") != "listed":
                continue

            date = clean_date(
                posting.get("source_posted_at"),
                True,
            )

            if date:
                return date

        return None

    fields = {
        "greenhouse": ["first_published", "updated_at"],
        "lever": ["createdAt"],
        "ashby": ["publishedAt"],
    }

    for field in fields.get(source, []):
        date = clean_date(job.get(field), True)

        if date:
            return date

    return None


def get_job_first_seen_at(record):
    job = record.get("job") or {}
    source = str(record.get("source") or "").lower()

    fields = {
        "headcount": "job_first_seen_at",
        "greenhouse": "first_published",
        "lever": "createdAt",
        "ashby": "publishedAt",
    }

    field = fields.get(source)

    return clean_date(job.get(field)) if field else None


def get_job_updated_at(record):
    job = record.get("job") or {}
    source = str(record.get("source") or "").lower()

    fields = {
        "headcount": "job_updated_at",
        "greenhouse": "updated_at",
    }

    field = fields.get(source)

    return clean_date(job.get(field)) if field else None


# Work arrangement

def clean_work_from_home(record):
    job = record.get("job") or {}
    value = get_value(job.get("work_arrangement"))

    if type(value) is bool:
        result = value
    else:
        result = None

        if isinstance(value, str):
            value = value.strip().lower()

            if value in ("remote", "fully remote", "work from home", "wfh"):
                result = True

            elif value in (
                "onsite", "on-site", "on site",
                "in_person", "in person",
                "hybrid", "in office"
            ):
                result = False

    if result is None:
        locations = []

        for source in get_source_records(record):
            if not isinstance(source, dict):
                continue

            source_job = source.get("job") or {}
            source_name = source.get("source")

            if source_name == "lever":
                categories = source_job.get("categories") or {}

                if isinstance(categories, dict):
                    locations.append(categories.get("location"))
                    locations.extend(categories.get("allLocations") or [])

            elif source_name == "ashby":
                locations.append(source_job.get("location"))

        locations = [
            location.strip().lower()
            for location in locations
            if isinstance(location, str) and location.strip()
        ]

        if locations and all(location == "remote" for location in locations):
            result = True

    description = clean_job_description(record) or ""

    office_required = re.search(
        r"\b(?:work|works|working)\s+from\s+"
        r"the\s+office\s+[1-5]\s+days?\s+a\s+week\b"
        r"|\bthis\s+(?:position|role|job)\s+is\s+"
        r"(?:based\s+)?on[- ]site\b",
        description,
        re.I,
    )

    if result is True and office_required:
        return None

    return result

# Employment type
def normalize_employment_type(value):
    value = get_value(value)

    if not isinstance(value, str):
        return "unknown"

    value = " ".join(
        value.lower()
        .replace("-", " ")
        .replace("_", " ")
        .split()
    )

    if re.search(r"\b(intern|internship)\b", value):
        return "internship"

    if value in ("parttime", "part time"):
        return "part_time"

    if value in ("fulltime", "full time", "full time employee"):
        return "full_time"

    if re.search(r"\b(contract|contractor)\b", value):
        return "contract"

    if re.search(r"\b(temporary|temp|seasonal)\b", value):
        return "temporary"

    return "unknown"


def employment_type_from_description(record):
    description = clean_job_description(record)

    if not description:
        return "unknown"

    patterns = {
        "full_time": [
            r"\bthis\s+(?:position|role|job)\s+is\s+"
            r"(?:a\s+)?full[-\s]?time\b",

            r"\b(?:the|this)\s+(?:position|role|job)\s+"
            r"(?:will\s+be|is\s+classified\s+as)\s+"
            r"full[-\s]?time\b",

            r"\bjob\s+schedule\s*[:\-]?\s*full[-\s]?time\b",

            r"\b(?:employment|job)\s+type\s*:\s*"
            r"full[-\s]?time\b",

            r"\bthis\s+is\s+a\s+full[-\s]?time\s+"
            r"(?:position|role|job)\b",
        ],
        "part_time": [
            r"\bthis\s+(?:position|role|job)\s+is\s+"
            r"(?:a\s+)?part[-\s]?time\b",

            r"\bthis\s+(?:position|role|job)\s+"
            r"will\s+work\s+part[-\s]?time\b",

            r"\bjob\s+schedule\s*[:\-]?\s*part[-\s]?time\b",

            r"\b(?:employment|job)\s+type\s*:\s*"
            r"part[-\s]?time\b",

            r"\bthis\s+is\s+a\s+part[-\s]?time\s+"
            r"(?:position|role|job)\b",
        ],
        "contract": [
            r"\bthis\s+(?:position|role|job)\s+is\s+"
            r"(?:a\s+)?contract(?:or)?\s+"
            r"(?:position|role|job)?\b",

            r"\b(?:employment|job)\s+type\s*:\s*contract\b",
        ],
        "temporary": [
            r"\bthis\s+(?:position|role|job)\s+is\s+"
            r"(?:a\s+)?temporary\b",

            r"\b(?:employment|job)\s+type\s*:\s*temporary\b",
        ],
    }

    matches = set()

    for employment_type, expressions in patterns.items():
        for expression in expressions:
            if re.search(expression, description, flags=re.I):
                matches.add(employment_type)
                break

    if len(matches) == 1:
        return next(iter(matches))

    return "unknown"


def clean_employment_type(record):
    values = []

    for source_record in get_source_records(record):
        if not isinstance(source_record, dict):
            continue

        job = source_record.get("job") or {}
        categories = job.get("categories") or {}

        for field in (
            "employmentType",
            "employment_type",
            "jobType",
            "job_type",
            "commitment",
        ):
            value = get_value(job.get(field))

            if isinstance(value, str) and value.strip():
                values.append(value)

        if isinstance(categories, dict):
            value = categories.get("commitment")

            if isinstance(value, str) and value.strip():
                values.append(value)

    recognized = set()

    for value in values:
        employment_type = normalize_employment_type(value)

        if employment_type != "unknown":
            recognized.add(employment_type)

    if len(recognized) == 1:
        return next(iter(recognized))

    if len(recognized) > 1:
        return "unknown"

    title = get_job_title(record) or ""

    if re.search(
        r"\b(intern|internship|internships)\b",
        title,
        flags=re.I,
    ):
        return "internship"

    return employment_type_from_description(record)


# Salary
def get_salary_range(data):
    if not isinstance(data, dict):
        return None

    currency = data.get(
        "currency",
        data.get("currencyCode"),
    )

    if currency != "USD":
        return None

    minimum = data.get("min", data.get("minValue"))
    maximum = data.get("max", data.get("maxValue"))

    if type(minimum) not in (int, float) or minimum <= 0:
        return None

    if maximum is None:
        maximum = minimum

    if type(maximum) not in (int, float) or maximum < minimum:
        return None

    interval = str(data.get("interval", "")).lower()

    if interval in ("year", "per-year-salary", "1 year"):
        period = "year"

    elif interval in ("hour", "per-hour-wage", "1 hour"):
        period = "hour"

    else:
        return None

    return period, minimum, maximum


def choose_salary(ranges):
    if not ranges or len(set(ranges)) != 1:
        return None

    period, minimum, maximum = ranges[0]

    return period, round((minimum + maximum) / 2, 2)


def is_total_compensation(text):
    if not isinstance(text, str):
        return False

    return bool(
        re.search(
            r"\bOTE\b|on.target.earnings|"
            r"salary\s*\+\s*commission|"
            r"total\s+(?:cash\s+)?compensation",
            text,
            re.I,
        )
    )


def salary_from_range(job):
    if is_total_compensation(job.get("salaryDescriptionPlain")):
        return None

    result = get_salary_range(job.get("salaryRange"))

    return choose_salary([result]) if result else None


def salary_from_postings(job):
    postings = job.get("postings") or []

    if not isinstance(postings, list):
        return None

    salaries = []
    invalid = False

    for posting in postings:
        if not isinstance(posting, dict):
            continue

        pay = posting.get("pay") or {}

        if (
            not isinstance(pay, dict)
            or pay.get("state") != "known"
        ):
            continue

        value = pay.get("value")

        if not isinstance(value, dict):
            continue

        ranges = value.get("ranges")

        if isinstance(ranges, list) and ranges:
            items = ranges
        else:
            items = [value]

        for item in items:
            if not isinstance(item, dict):
                invalid = True
                continue

            if is_total_compensation(item.get("label")):
                invalid = True
                continue

            result = get_salary_range(item)

            if result:
                salaries.append(result)
            else:
                invalid = True

    if invalid:
        return None

    return choose_salary(salaries)


def salary_from_compensation(job):
    compensation = job.get("compensation") or {}

    if not isinstance(compensation, dict):
        return None

    tiers = compensation.get("compensationTiers") or []

    if not isinstance(tiers, list):
        return None

    salaries = []
    invalid = False

    for tier in tiers:
        if not isinstance(tier, dict):
            continue

        title = str(tier.get("title") or "").lower()

        if "usa" not in title and "united states" not in title:
            continue

        for component in tier.get("components") or []:
            if not isinstance(component, dict):
                continue

            if component.get("compensationType") != "Salary":
                continue

            result = get_salary_range(component)

            if result:
                salaries.append(result)
            else:
                invalid = True

    if invalid:
        return None

    return choose_salary(salaries)

# Check clearly stated annual base salary
def salary_from_description(record):
    description = clean_job_description(record)

    if not description:
        return None

    pattern = (
        r"(?im)^[ \t]*Base Salary Range[ \t]*:?"
        r"\s*\$\s*([\d,]+)\s*[–—-]\s*"
        r"\$\s*([\d,]+)\s*USD\b"
    )

    matches = re.findall(pattern, description)

    if len(matches) != 1:
        return None

    minimum, maximum = matches[0]

    minimum = float(minimum.replace(",", ""))
    maximum = float(maximum.replace(",", ""))

    if minimum <= 0 or maximum < minimum:
        return None

    return round((minimum + maximum) / 2, 2)

def clean_salary(record):
    job = record.get("job") or {}

    for result in (
        salary_from_range(job),
        salary_from_postings(job),
        salary_from_compensation(job),
    ):
        if result is None:
            continue

        period, average = result

        if period == "year":
            return average, None

        if period == "hour":
            return None, average

    annual_salary = salary_from_description(record)

    if annual_salary is not None:
        return annual_salary, None

    return None, None


# US locations
STATES = {
    "AL": "Alabama",
    "AK": "Alaska",
    "AZ": "Arizona",
    "AR": "Arkansas",
    "CA": "California",
    "CO": "Colorado",
    "CT": "Connecticut",
    "DE": "Delaware",
    "FL": "Florida",
    "GA": "Georgia",
    "HI": "Hawaii",
    "ID": "Idaho",
    "IL": "Illinois",
    "IN": "Indiana",
    "IA": "Iowa",
    "KS": "Kansas",
    "KY": "Kentucky",
    "LA": "Louisiana",
    "ME": "Maine",
    "MD": "Maryland",
    "MA": "Massachusetts",
    "MI": "Michigan",
    "MN": "Minnesota",
    "MS": "Mississippi",
    "MO": "Missouri",
    "MT": "Montana",
    "NE": "Nebraska",
    "NV": "Nevada",
    "NH": "New Hampshire",
    "NJ": "New Jersey",
    "NM": "New Mexico",
    "NY": "New York",
    "NC": "North Carolina",
    "ND": "North Dakota",
    "OH": "Ohio",
    "OK": "Oklahoma",
    "OR": "Oregon",
    "PA": "Pennsylvania",
    "RI": "Rhode Island",
    "SC": "South Carolina",
    "SD": "South Dakota",
    "TN": "Tennessee",
    "TX": "Texas",
    "UT": "Utah",
    "VT": "Vermont",
    "VA": "Virginia",
    "WA": "Washington",
    "WV": "West Virginia",
    "WI": "Wisconsin",
    "WY": "Wyoming",
    "DC": "District of Columbia",
}

STATE_LOOKUP = {
    name.lower(): code
    for code, name in STATES.items()
}

STATE_LOOKUP.update({
    code.lower(): code
    for code in STATES
})

STATE_LOOKUP.update({
    "washington d.c.": "DC",
    "washington dc": "DC",
    "d.c.": "DC",
})

US_COUNTRIES = {
    "us",
    "usa",
    "united states",
    "united states of america",
}

FOREIGN_COUNTRIES = {
    "canada",
    "united kingdom",
    "uk",
    "france",
    "germany",
    "india",
    "ireland",
    "australia",
    "spain",
    "italy",
    "netherlands",
    "mexico",
    "singapore",
    "poland",
    "portugal",
}

FOREIGN_CITIES = {
    "london",
    "paris",
    "montreal",
}

CITY_LOOKUP = {
    "san francisco": "San Francisco, CA",
    "san fransisco": "San Francisco, CA",
    "new york city": "New York, NY",
    "seattle": "Seattle, WA",
    "san mateo": "San Mateo, CA",
}

CITY_CORRECTIONS = {
    "san fransisco": "San Francisco",
    "new york city": "New York",
}

IGNORED_LOCATIONS = {
    "",
    "hybrid",
    "remote",
    "onsite",
    "on-site",
    "on site",
    "in office",
    "in-office",
    "in person",
    "in-person",
    "flexible",
    "unknown",
    "n/a",
    "various",
    "multiple locations",
    "open to any compeer location",
    "any tegna station location",
}

US_REMOTE_VALUES = {
    "united states",
    "united states of america",
    "us",
    "usa",
    "remote us",
    "us remote",
    "remote usa",
    "remote (us)",
    "remote united states",
    "remote-us",
    "remote - united states",
}


# Greenhouse station locations
GREENHOUSE_OFFICE_LOCATIONS = {
    "WBIR-TV Knoxville": "Knoxville, TN",
    "KPNX-TV Phoenix": "Phoenix, AZ",
    "WWL WUPL-TV New Orleans": "New Orleans, LA",
    "KSDK-TV Saint Louis": "St. Louis, MO",
    "WTSP-TV Tampa": "Tampa, FL",
    "WBNS-TV Columbus": "Columbus, OH",
    "WFAA-TV Dallas": "Dallas, TX",
    "KWES-TV Midland-Odessa": "Midland-Odessa, TX",
    "WTLV WJXX-TV Jacksonville": "Jacksonville, FL",
    "WXIA WATL-TV Atlanta": "Atlanta, GA",
    "WCNC-TV Charlotte": "Charlotte, NC",
    "KFSM-TV Fayetteville": "Fayetteville, AR",
    "WGRZ-TV Buffalo": "Buffalo, NY",
    "KHOU-TV Houston": "Houston, TX",
    "WQAD-TV Davenport": "Davenport, IA",
    "KYTX-TV Tyler": "Tyler, TX",
    "KUSA KTVD-TV Denver": "Denver, CO",
    "WVEC-TV Norfolk": "Norfolk, VA",
    "KENS-TV San Antonio": "San Antonio, TX",
    "KXTV-TV Sacramento": "Sacramento, CA",
    "WMAZ-TV Macon": "Macon, GA",
    "WATN WLMT-TV Memphis": "Memphis, TN",
    "KING KONG-TV Seattle": "Seattle, WA",
    "KFMB-TV San Diego": "San Diego, CA",
    "KTVB-TV Boise": "Boise, ID",
    "WTIC WCCT-TV Hartford": "Hartford, CT",
    "WKYC-TV Cleveland": "Cleveland, OH",
    "WCSH-TV Portland": "Portland, ME",
    "WTHR-TV Indianapolis": "Indianapolis, IN",
    "WUSA-TV Washington": "Washington, DC",
    "WNEP-TV Wilkes Barre": "Wilkes-Barre, PA",
    "KGW-TV Portland": "Portland, OR",
    "WPMT-TV Harrisburg": "Harrisburg, PA",
    "WTOL-TV Toledo": "Toledo, OH",
    "KREM KSKN-TV Spokane": "Spokane, WA",
    "WOI KCWI-TV Des Moines": "Des Moines, IA",
    "WZZM-TV Grand Rapids": "Grand Rapids, MI",
    "KIII-TV Corpus Christi": "Corpus Christi, TX",
    "KCEN KAGS-TV Temple": "Temple, TX",
    "KARE-TV Minneapolis": "Minneapolis, MN",
    "KIDY KXVA-TV San Angelo": "San Angelo, TX",
    "WFMY-TV Greensboro": "Greensboro, NC",
    "KBMT KJAC-TV Beaumont": "Beaumont, TX",
    "WLBZ-TV Bangor": "Bangor, ME",
    "WHAS-TV Louisville": "Louisville, KY",
    "KVUE-TV Austin": "Austin, TX",
    "KTHV-TV Little Rock": "Little Rock, AR",
    "WZDX-TV Huntsville": "Huntsville, AL",
}


def clean_string(value):
    if not isinstance(value, str):
        return ""

    return " ".join(value.strip().split())


def state_code(value):
    value = clean_string(value)

    if value.upper().startswith("US-"):
        value = value[3:]

    return STATE_LOOKUP.get(value.lower())


def clean_city(value):
    value = clean_string(value)

    return CITY_CORRECTIONS.get(value.lower(), value)


def remove_duplicate_locations(locations):
    result = []

    for location in locations:
        if location and location not in result:
            result.append(location)

    if "United States" in result and len(result) > 1:
        result.remove("United States")

    return result


def normalize_location(city=None, region=None, country=None):
    country = clean_string(country).lower()

    if country and country not in US_COUNTRIES:
        return None

    city = clean_city(city)
    state = state_code(region)

    if city and state:
        return f"{city}, {state}"

    if state:
        return state

    if country in US_COUNTRIES:
        return "United States"

    return None


def clean_canonical_locations(record):
    job = record.get("job") or {}
    raw = job.get("locations")

    if not isinstance(raw, list):
        return []

    cleaned = []

    for item in raw:
        if not isinstance(item, dict):
            continue

        if item.get("state") != "known":
            continue

        value = item.get("value")

        if not isinstance(value, dict):
            continue

        location = normalize_location(
            value.get("city"),
            value.get("region"),
            value.get("country"),
        )

        if location:
            cleaned.append(location)

    return remove_duplicate_locations(cleaned)


def get_postal_address(item):
    if not isinstance(item, dict):
        return None

    address = item.get("address")

    if isinstance(address, dict):
        postal = address.get("postalAddress")

        if isinstance(postal, dict):
            return postal

    postal = item.get("postalAddress")

    return postal if isinstance(postal, dict) else None


def clean_ats_address(item):
    postal = get_postal_address(item)

    if not postal:
        return None

    return normalize_location(
        postal.get("addressLocality"),
        postal.get("addressRegion"),
        postal.get("addressCountry"),
    )


def clean_office_location(value):
    if not isinstance(value, str):
        return []

    locations = []

    for part in value.split(";"):
        name = clean_string(part)

        if not name:
            continue

        mapped = GREENHOUSE_OFFICE_LOCATIONS.get(name)

        if mapped:
            locations.append(mapped)
        else:
            locations.extend(clean_location_text(name))

    return remove_duplicate_locations(locations)


def clean_location_text(value):
    if not isinstance(value, str):
        return []

    text = clean_string(value)

    if not text:
        return []

    text = re.sub(
        r"\s*\(HQ\)\s*$",
        "",
        text,
        flags=re.I,
    ).strip()

    lower = text.lower()

    remote = " ".join(
    re.sub(r"[-(),_/]+", " ", lower).split()
    )

    if remote in {
        "remote us",
        "remote usa",
        "remote united states",
        "remote united states of america",
        "us remote",
        "usa remote",
    }:
        return ["United States"]

    if lower == "wichita metro area":
        return ["Wichita Metro Area, KS"]

    if lower == "san francisco or seattle | usa":
        return ["San Francisco, CA", "Seattle, WA"]

    if lower in IGNORED_LOCATIONS or re.fullmatch(
        r"in\s*[- ]\s*(?:office|person)",
        lower,
    ):
        return []

    if lower in US_REMOTE_VALUES:
        return ["United States"]

    if (
        lower in FOREIGN_CITIES
        or lower in FOREIGN_COUNTRIES
        or lower.startswith("remote canada")
    ):
        return []

    country_parts = [
        part.strip().lower()
        for part in text.split(",")
    ]

    if (
        len(country_parts) > 1
        and all(
            part in US_COUNTRIES or part in FOREIGN_COUNTRIES
            for part in country_parts
        )
    ):
        if any(part in US_COUNTRIES for part in country_parts):
            return ["United States"]

        return []

    if any(
        re.search(
            r",\s*" + re.escape(country) + r"$",
            lower,
        )
        for country in FOREIGN_COUNTRIES
    ):
        return []

    if lower == "san francisco, new york city":
        return ["San Francisco, CA", "New York, NY"]

    if lower in CITY_LOOKUP:
        return [CITY_LOOKUP[lower]]

    text = re.sub(
        r",\s*(?:United States(?: of America)?|USA|US)$",
        "",
        text,
        flags=re.I,
    ).strip()

    if text.lower() in ("washington, d.c.", "washington, dc"):
        return ["Washington, DC"]

    if ";" in text:
        locations = []

        for part in text.split(";"):
            locations.extend(clean_location_text(part.strip()))

        return remove_duplicate_locations(locations)

    match = re.fullmatch(
        r"\s*([A-Za-z]{2})\s*-\s*"
        r"([A-Za-z][A-Za-z .'-]*)\s*",
        text,
    )

    if match:
        region, city = match.groups()
        state = state_code(region)

        if state:
            return [f"{clean_city(city)}, {state}"]

    parts = [part.strip() for part in text.split(",")]

    if len(parts) == 2:
        city, region = parts
        state = state_code(region)

        if city and state:
            return [f"{clean_city(city)}, {state}"]

    state = state_code(text)

    if state:
        return [state]

    return []


def clean_ats_locations(record):
    cleaned = []

    for source in get_source_records(record):
        if not isinstance(source, dict):
            continue

        job = source.get("job") or {}
        primary = job.get("location")

        if isinstance(primary, str):
            cleaned.extend(clean_location_text(primary))

        elif isinstance(primary, dict):
            if get_postal_address(primary):
                location = clean_ats_address(primary)

                if location:
                    cleaned.append(location)

            else:
                cleaned.extend(
                    clean_office_location(primary.get("name"))
                )

        categories = job.get("categories") or {}

        if isinstance(categories, dict):
            cleaned.extend(
                clean_location_text(categories.get("location"))
            )

            for item in categories.get("allLocations") or []:
                cleaned.extend(clean_location_text(item))

        for item in job.get("secondaryLocations") or []:
            if not isinstance(item, dict):
                continue

            if get_postal_address(item):
                location = clean_ats_address(item)

                if location:
                    cleaned.append(location)

            else:
                cleaned.extend(
                    clean_location_text(item.get("location"))
                )

        for office in job.get("offices") or []:
            if not isinstance(office, dict):
                continue

            location = office.get("location")

            if isinstance(location, str):
                cleaned.extend(clean_location_text(location))

            else:
                cleaned.extend(
                    clean_office_location(office.get("name"))
                )

    return remove_duplicate_locations(cleaned)


def clean_job_locations(record):
    canonical = clean_canonical_locations(record)

    if canonical:
        return canonical, "canonical"

    recovered = clean_ats_locations(record)

    if recovered:
        return recovered, "ats_recovered"

    return [], "unverified"


# Skills
SKILLS = {
    "Programming Language": [
        "Python", "Java", "JavaScript", "TypeScript",
        "C++", "C#", "Scala", "Ruby", "PHP",
        "Kotlin", "Swift", "Rust", "MATLAB",
    ],
    "Database & Query": [
        "SQL", "PostgreSQL", "MySQL", "SQL Server",
        "MongoDB", "Oracle Database", "Redis",
        "Snowflake", "BigQuery", "Redshift",
        "Databricks", "DuckDB", "NoSQL",
    ],
    "Cloud Platform": [
        "AWS", "Azure", "GCP", "Google Cloud",
        "Amazon Web Services", "Microsoft Azure",
    ],
    "Data Engineering": [
        "Spark", "Apache Spark", "PySpark", "Airflow",
        "dbt", "Kafka", "Hadoop", "Hive", "Flink",
        "ETL", "ELT", "Data Pipeline", "Data Pipelines",
        "Data Warehouse", "Data Warehousing",
        "Data Lake", "Data Modeling", "Data Integration",
    ],
    "Data Analytics & BI": [
        "Excel", "Power BI", "Tableau", "Looker",
        "Pandas", "NumPy", "Matplotlib",
        "Seaborn", "DAX", "Power Query",
        "Data Analysis", "Data Visualization",
        "Statistical Analysis",
    ],
    "DevOps & Tools": [
        "Docker", "Kubernetes", "Git", "GitHub",
        "Jenkins", "Terraform", "Linux", "Bash",
        "CI/CD", "GitLab", "Ansible",
    ],
    "AI & Machine Learning": [
        "Machine Learning", "Deep Learning",
        "TensorFlow", "PyTorch", "Scikit-learn",
        "NLP", "LLM", "Generative AI",
        "Computer Vision",
    ],
    "Web Development": [
        "React", "Angular", "Vue", "Node.js",
        "HTML", "CSS", "Django", "Flask",
        "FastAPI", "REST API", "GraphQL",
    ],
    "Finance & Accounting": [
        "Accounting", "Financial Modeling",
        "Financial Analysis", "Financial Reporting",
        "Financial Planning", "Financial Forecasting",
        "Budgeting", "Forecasting", "General Ledger",
        "Accounts Payable", "Accounts Receivable",
        "Bank Reconciliation", "Financial Statements",
        "GAAP", "IFRS", "SOX", "Auditing",
        "Internal Audit", "Tax Compliance",
        "Payroll", "Valuation", "Due Diligence",
        "Risk Assessment", "Underwriting",
        "Credit Analysis", "Credit Risk",
        "Financial Risk", "Portfolio Management",
    ],
    "Business & Operations": [
        "Business Analysis", "Business Development",
        "Operations Management", "Process Improvement",
        "Strategic Planning", "Vendor Management",
        "Supply Chain Management", "Inventory Management",
        "Procurement", "Quality Assurance",
        "Compliance Management", "Change Management",
        "System Integration", "Technical Consulting",
        "Business Process Improvement",
        "Requirements Gathering", "Stakeholder Engagement",
    ],
    "Sales & Marketing": [
        "Salesforce", "CRM", "Sales Strategy",
        "Lead Generation", "Account Management",
        "Customer Relationship Management",
        "Digital Marketing", "Content Marketing",
        "SEO", "Google Analytics", "Market Research",
        "Brand Management", "Email Marketing",
    ],
    "Healthcare & Research": [
        "Clinical Research", "Clinical Trials",
        "Patient Care", "Electronic Health Records",
        "Medical Coding", "HIPAA", "Research Methods",
        "Laboratory Testing",
    ],
    "Engineering & Design": [
        "AutoCAD", "SolidWorks", "CAD", "Figma",
        "Adobe Photoshop", "Adobe Illustrator",
        "UI Design", "UX Design", "Product Design",
        "Technical Documentation",
    ],
    "Soft Skills": [
        "Communication", "Leadership", "Problem Solving",
        "Teamwork", "Collaboration", "Time Management",
        "Project Management", "Critical Thinking",
        "Negotiation", "Conflict Resolution",
        "Decision Making", "Stakeholder Management",
        "Presentation Skills", "Customer Service",
    ],
}

SKILL_ALIASES = {
    "Google Cloud": "GCP",
    "Amazon Web Services": "AWS",
    "Microsoft Azure": "Azure",
    "Apache Spark": "Spark",
    "Data Pipelines": "Data Pipeline",
    "Data Warehousing": "Data Warehouse",
    "Customer Relationship Management": "CRM",
}


def get_skills_description(record):
    fields = (
        "descriptionPlain",
        "description",
        "descriptionHtml",
        "content",
        "description_text",
        "description_html",
    )

    def find_text(data):
        if not isinstance(data, dict):
            return ""

        for field in fields:
            value = get_value(data.get(field))

            if isinstance(value, str) and value.strip():
                return html.unescape(value)

        return ""

    job = record.get("job") or {}
    description = find_text(job)

    if description:
        return description

    description = find_text(record)

    if description:
        return description

    for source in get_source_records(record):
        if not isinstance(source, dict):
            continue

        description = find_text(source.get("job"))

        if description:
            return description

    return ""


def extract_skills(description):
    if not isinstance(description, str):
        return []

    found = []
    seen = set()

    def add_skill(name, skill_type):
        key = name.lower()

        if key not in seen:
            seen.add(key)

            found.append({
                "skill_name": name,
                "skill_type": skill_type,
            })

    for skill_type, names in SKILLS.items():
        for name in names:
            pattern = (
                r"(?<![A-Za-z0-9])"
                + re.escape(name)
                + r"(?![A-Za-z0-9])"
            )

            if re.search(pattern, description, re.I):
                clean_name = SKILL_ALIASES.get(name, name)
                add_skill(clean_name, skill_type)

    go_pattern = (
        r"\bGolang\b"
        r"|\bGo programming language\b"
        r"|\bprogramming (?:in|with) Go\b"
        r"|\bGo\s*/\s*Golang\b"
        r"|\b(?:Python|Java|Scala|Rust|C\+\+|C#)"
        r"\s*[,/]\s*Go\b"
        r"|\bGo\s*[,/]\s*"
        r"(?:Python|Java|JavaScript|TypeScript|"
        r"Scala|Rust|C\+\+|C#)\b"
    )

    if re.search(go_pattern, description, re.I):
        add_skill("Go", "Programming Language")

    r_pattern = (
        r"\bR programming\b"
        r"|\bR language\b"
        r"|\bRStudio\b"
        r"|\bPython\s*(?:and|/|,)\s*R\b"
    )

    if re.search(r_pattern, description, re.I):
        add_skill("R", "Programming Language")

    return found


# Job availability
def load_availability():
    if not AVAILABILITY_FILE.exists():
        return {}

    with AVAILABILITY_FILE.open(encoding="utf-8") as file:
        data = json.load(file)

    if not isinstance(data, dict):
        raise ValueError("Invalid availability JSON")

    return data

def availability_record_key(record):
    source = str(record["source"]).lower()
    job_id = str(record["job_id"])
    board = ""

    if source != "headcount":
        for identity in record.get("identities", []):
            if (
                len(identity) == 3
                and identity[0] == source
            ):
                board = str(identity[1]).lower()
                break

    return json.dumps(
        [source, board, job_id],
        ensure_ascii=False,
        separators=(",", ":"),
    )


def find_saved_availability(record, cache):
    entry = cache.get(
        str(record["job_id"]), {}
    )

    if not isinstance(entry, dict):
        return {}

    variants = entry.get("variants")

    if isinstance(variants, dict):
        saved = variants.get(
            availability_record_key(record), {}
        )

        if isinstance(saved, dict):
            return saved

        return {}

    return {}

def add_saved_availability(jobs, cache=None):
    if cache is None:
        cache = load_availability()

    for row in jobs:
        saved = cache.get(
            str(row["job_record_key"]),
            {},
        )

        if not isinstance(saved, dict):
            saved = {}

        status = saved.get("job_status", "unknown")

        if status == "not_listed":
            status = "closed"

        if status not in ("active", "closed", "unknown"):
            status = "unknown"

        saved_url = clean_job_url(saved.get("job_url"))
        current_url = clean_job_url(row.get("job_url"))

        if (
            saved_url
            and current_url
            and saved_url != current_url
        ):
            status = "unknown"
            checked = None

        else:
            checked = clean_date(saved.get("last_checked_at"))

        row["job_status"] = status
        row["last_checked_at"] = checked

    return jobs


# Transform job records
def transform_jobs(raw_jobs, title_rows):
    if len(raw_jobs) != len(title_rows):
        raise ValueError("Job title count mismatch")

    availability = load_availability()
    transformed = []

    for record, title_record in zip(raw_jobs, title_rows):
        if not isinstance(record, dict):
            raise ValueError("Invalid job record")

        if title_record.get("_not_job_listing"):
            raise ValueError(
                "Non-job listing passed to transformation"
            )

        job_record_key = record.get("job_id")

        if job_record_key is None or str(job_record_key) == "":
            raise ValueError("Missing original job identifier")

        locations, location_status = clean_job_locations(record)
        salary_year, salary_hour = clean_salary(record)
        job_url = get_job_url(record)

        saved = find_saved_availability(
            record,
            availability,
        )

        saved_url = clean_job_url(
            saved.get("job_url")
        )

        if saved_url:
            job_url = saved_url

        job_status = saved.get(
            "job_status", "unknown"
        )

        if job_status not in (
            "active", "closed", "unknown"
        ):
            job_status = "unknown"

        last_checked_at = clean_date(
            saved.get("last_checked_at")
        )

        if not last_checked_at:
            job_status = "unknown"

        skills = extract_skills(
            get_skills_description(record)
        )

        row = {
            "job_record_key": str(job_record_key),
            "job_title": clean_job_title(record),
            "job_title_short": title_record["job_title_short"],
            "company_name": clean_company_name(record),
            "company_url": get_company_url(record),
            "job_description": clean_job_description(record),
            "job_url": job_url,
            "job_status": job_status,
            "last_checked_at": last_checked_at,
            "_availability_matched": bool(saved),
            "job_posted_date": clean_job_posted_date(
                record,
                job_url,
            ),
            "job_locations": locations,
            "location_status": location_status,
            "work_from_home": clean_work_from_home(record),
            "employment_type": clean_employment_type(record),
            "salary_year_avg": salary_year,
            "salary_hour_avg": salary_hour,
            "job_first_seen_at": get_job_first_seen_at(record),
            "job_updated_at": get_job_updated_at(record),
            "skills": skills,
        }

        row.update(classify_job(record))
        transformed.append(row)

    return transformed


# Original source posting identities
def get_source_board(source, url, explicit_board=None):
    explicit_board = get_value(explicit_board)

    if isinstance(explicit_board, str) and explicit_board.strip():
        return explicit_board.strip().lower()

    parsed = urlsplit(url)
    host = (parsed.hostname or "").lower()

    parts = [
        part
        for part in parsed.path.split("/")
        if part
    ]

    if source in ("greenhouse", "lever", "ashby"):
        if parts:
            return parts[0].lower()

    return host


def get_source_postings(record):
    postings = []
    seen = set()

    def add_posting(source, source_id, url, board=None):
        source = get_value(source)
        source_id = get_value(source_id)
        url = clean_job_url(url)

        if source is None or source_id is None or not url:
            return

        source = str(source).strip().lower()
        source_id = str(source_id).strip()

        if not source or not source_id:
            return

        board = get_source_board(source, url, board)

        key = (
            source,
            board,
            source_id,
        )

        if key not in seen:
            seen.add(key)

            postings.append({
                "source": source,
                "source_board": board,
                "source_job_id": source_id,
                "posting_url": url,
            })

    for item in get_source_records(record):
        if not isinstance(item, dict):
            continue

        source = str(item.get("source") or "").lower()
        job = item.get("job") or {}

        source_id = (
            item.get("job_id")
            or job.get("id")
        )

        board = (
            item.get("board")
            or item.get("board_token")
            or item.get("board_name")
        )

        if source == "greenhouse":
            add_posting(
                source,
                source_id,
                job.get("absolute_url"),
                board,
            )

        elif source == "lever":
            add_posting(
                source,
                source_id,
                job.get("hostedUrl") or job.get("applyUrl"),
                board,
            )

        elif source == "ashby":
            add_posting(
                source,
                source_id,
                job.get("jobUrl") or job.get("applyUrl"),
                board,
            )

    for posting in get_headcount_postings(record):
        if not isinstance(posting, dict):
            continue

        add_posting(
            posting.get("source"),
            posting.get("source_posting_id"),
            posting.get("posting_url")
            or posting.get("application_url"),
            posting.get("source_board"),
        )

    return postings


# Validate transformed records
def validate_jobs(original, transformed):
    if len(original) != len(transformed):
        raise ValueError("Job count mismatch")

    ids = [
        row["job_record_key"]
        for row in transformed
    ]

    if any(not job_id for job_id in ids):
        raise ValueError("Missing job identifier")

    if len(ids) != len(set(ids)):
        raise ValueError("Duplicate job identifiers")

    valid_employment = {
        "full_time",
        "part_time",
        "contract",
        "internship",
        "temporary",
        "unknown",
    }

    valid_auth = {
        "unknown",
        "accepted",
        "not_accepted",
        "offered",
        "not_offered",
        "review",
    }

    for row in transformed:
        if not row["company_name"]:
            raise ValueError("Missing company name")

        if not row["job_title_short"]:
            raise ValueError("Missing short job title")

        if not re.fullmatch(
            r"[A-Za-z0-9]+(?: [A-Za-z0-9]+)*",
            row["job_title_short"],
        ):
            raise ValueError("Invalid short job title")

        if row["employment_type"] not in valid_employment:
            raise ValueError("Invalid employment type")

        if type(row["work_from_home"]) not in (
            bool,
            type(None),
        ):
            raise ValueError("Invalid work_from_home")

        if type(row["employer_everify"]) not in (
            bool,
            type(None),
        ):
            raise ValueError("Invalid employer_everify")

        if not isinstance(row["job_locations"], list):
            raise ValueError("Invalid job locations")

        if len(row["job_locations"]) != len(set(row["job_locations"])):
            raise ValueError("Duplicate job locations")

        if row["location_status"] not in (
            "canonical",
            "ats_recovered",
            "unverified",
        ):
            raise ValueError("Invalid location status")

        if (
            row["location_status"] == "unverified"
            and row["job_locations"]
        ):
            raise ValueError("Unverified job has locations")

        for field in ("salary_year_avg", "salary_hour_avg"):
            value = row[field]

            if value is not None:
                if type(value) not in (int, float) or value <= 0:
                    raise ValueError(f"Invalid {field}")

        if (
            row["salary_year_avg"] is not None
            and row["salary_hour_avg"] is not None
        ):
            raise ValueError("Both salary periods populated")

        if row["job_status"] not in (
            "active",
            "closed",
            "unknown",
        ):
            raise ValueError("Invalid job status")

        for field in AUTH_FIELDS:
            if row[field] not in valid_auth:
                raise ValueError(f"Invalid {field}")

            if (
                row[field] != "unknown"
                and not row["authorization_evidence"].get(field)
            ):
                raise ValueError(
                    f"Missing authorization evidence: {field}"
                )

        if row["last_checked_at"] is not None:
            if clean_date(row["last_checked_at"]) is None:
                raise ValueError("Invalid last_checked_at")

        if row["job_posted_date"] is not None:
            if clean_date(
                row["job_posted_date"],
                True,
            ) is None:
                raise ValueError("Invalid posted date")

        for field in ("job_first_seen_at", "job_updated_at"):
            value = row[field]

            if value is not None and clean_date(value) is None:
                raise ValueError(f"Invalid {field}")

        if not isinstance(row["skills"], list):
            raise ValueError("Invalid skills")

        seen = set()

        for skill in row["skills"]:
            name = skill.get("skill_name")
            skill_type = skill.get("skill_type")

            if not name or skill_type not in SKILLS:
                raise ValueError("Invalid skill record")

            if name.lower() in seen:
                raise ValueError("Duplicate skill")

            seen.add(name.lower())


# Select U.S. student opportunities before staging.


def classify_opportunity(record, row):

    if not row.get("job_description"):
        return "review", "missing_job_description"

    locations = row.get("job_locations") or []
    location_status = row.get("location_status")

    # Locations were already cleaned against U.S. states/country.
    if not locations or location_status not in (
        "canonical",
        "ats_recovered",
    ):
        return "review", "us_location_unverified"

    for location in locations:
        if not isinstance(location, str):
            return "review", "invalid_us_location"

        if location == "United States":
            continue

        if state_code(location):
            continue

        if "," in location:
            state = location.rsplit(",", 1)[-1].strip()

            if state in STATES:
                continue

        return "review", "invalid_us_location"

    # One source of truth for authorization eligibility.
    eligibility = row.get("eligibility_status")
    reasons = row.get("eligibility_reasons") or []

    if eligibility == "exclude":
        if not reasons:
            return "review", "missing_restriction_evidence"

        return "exclude", sorted(reasons)[0]

    if eligibility == "review":
        return "review", "authorization_requires_review"

    if eligibility != "keep":
        return "review", "authorization_not_classified"

    opt = row.get("opt_status", "unknown")
    cpt = row.get("cpt_status", "unknown")
    stem = row.get("stem_opt_status", "unknown")

    # Explicit rejection of all three student work programs.
    if all(
        value == "not_accepted"
        for value in (opt, cpt, stem)
    ):
        return "exclude", "student_programs_not_accepted"

    # OPT rejected without an accepted CPT alternative.
    if opt == "not_accepted" and cpt != "accepted":
        return "review", "opt_rejected_cpt_unconfirmed"

    if any(
        value == "review"
        for value in (opt, cpt, stem)
    ):
        return "review", "student_program_conflict"

    # No sponsorship is not the same as no OPT/CPT.
    return "keep", None


def select_opportunities(
    original,
    transformed,
    report=None,
):
    if len(original) != len(transformed):
        raise ValueError(
            "Source and transformation count mismatch"
        )

    selected_original = []
    selected_rows = []
    counts = Counter()

    for record, row in zip(original, transformed):
        decision, reason = classify_opportunity(
            record,
            row,
        )

        if decision == "keep" and not get_source_postings(record):
            decision = "review"
            reason = "missing_source_identity"

        counts[decision] += 1

        if reason:
            counts[reason] += 1

        if decision == "keep":
            selected_original.append(record)
            selected_rows.append(row)

    if (
        counts["keep"]
        + counts["exclude"]
        + counts["review"]
        != len(original)
    ):
        raise ValueError("Job selection count mismatch")

    if report is not None:
        report["selection"] = dict(counts)

    return selected_original, selected_rows



# Prepare records without creating permanent IDs
def prepare_database_tables(
    original,
    transformed,
    report=None,
):
    if len(original) != len(transformed):
        raise ValueError(
            "Source and transformation count mismatch"
        )

    original, transformed = select_opportunities(
        original,
        transformed,
        report,
    )

    tables = {
        name: []
        for name in STAGING_COLUMNS
    }

    companies = {}
    skills = {}
    job_skill_pairs = set()
    source_identities = {}

    review = {
        "jobs_without_source_identity": [],
        "jobs_with_source_conflicts": [],
    }

    for record, row in zip(original, transformed):
        job_record_key = row["job_record_key"]

        company_name = row["company_name"]
        company_key = company_name.casefold()

        if company_key not in companies:
            company = {
                "company_key": company_key,
                "company_name": company_name,
                "company_url": row["company_url"],
            }

            companies[company_key] = company
            tables["company_dim"].append(company)

        elif (
            companies[company_key]["company_url"] is None
            and row["company_url"]
        ):
            companies[company_key]["company_url"] = row["company_url"]

        job_row = {
            "job_record_key": job_record_key,
            "company_key": company_key,
        }

        for column in STAGING_COLUMNS["job_postings_fact"][2:]:
            job_row[column] = row[column]

        tables["job_postings_fact"].append(job_row)

        authorization = {
            "job_record_key": job_record_key
        }

        for column in STAGING_COLUMNS["job_authorization"][1:]:
            authorization[column] = row[column]

        tables["job_authorization"].append(authorization)

        for skill in row["skills"]:
            skill_name = skill["skill_name"]
            skill_type = skill["skill_type"]

            skill_key = (
                skill_type.casefold()
                + ":"
                + skill_name.casefold()
            )

            if skill_key not in skills:
                skill_row = {
                    "skill_key": skill_key,
                    "skill_name": skill_name,
                    "skill_type": skill_type,
                }

                skills[skill_key] = skill_row
                tables["skills_dim"].append(skill_row)

            relationship = (
                job_record_key,
                skill_key,
            )

            if relationship not in job_skill_pairs:
                job_skill_pairs.add(relationship)

                tables["skills_job_dim"].append({
                    "job_record_key": job_record_key,
                    "skill_key": skill_key,
                })

        source_postings = get_source_postings(record)

        if not source_postings:
            review["jobs_without_source_identity"].append(
                job_record_key
            )

        for posting in source_postings:
            identity = (
                posting["source"],
                posting["source_board"],
                posting["source_job_id"],
            )

            existing_job = source_identities.get(identity)

            if (
                existing_job is not None
                and existing_job != job_record_key
            ):
                review["jobs_with_source_conflicts"].append({
                    "identity": identity,
                    "first_job": existing_job,
                    "second_job": job_record_key,
                })

            source_identities[identity] = job_record_key

            tables["job_source_postings"].append({
                "job_record_key": job_record_key,
                "source": posting["source"],
                "source_board": posting["source_board"],
                "source_job_id": posting["source_job_id"],
                "posting_url": posting["posting_url"],
            })

    return tables, review

# Inspect jobs sharing the same source identity
def inspect_source_conflicts(tables, review):

    conflicts = review["jobs_with_source_conflicts"]

    if not conflicts:
        print("No source identity conflicts found.")
        return

    jobs = {
        row["job_record_key"]: row
        for row in tables["job_postings_fact"]
    }

    companies = {
        row["company_key"]: row
        for row in tables["company_dim"]
    }

    postings = {}

    for row in tables["job_source_postings"]:
        job_key = row["job_record_key"]
        postings.setdefault(job_key, []).append(row)

    print("\nSOURCE IDENTITY CONFLICT DETAILS")
    print("=" * 60)

    for number, conflict in enumerate(conflicts, start=1):

        print(f"\nCONFLICT {number}")
        print("Source identity:", conflict["identity"])

        for job_key in (
            conflict["first_job"],
            conflict["second_job"]
        ):

            print("\nJob record:", job_key)

            job = jobs.get(job_key)

            if not job:
                print("Job record not found")
                continue

            company = companies.get(
                job["company_key"], {}
            )

            print("Company:", company.get("company_name"))
            print("Title:", job.get("job_title"))
            print("Location:", job.get("job_locations"))
            print("Job URL:", job.get("job_url"))
            print("Status:", job.get("job_status"))

            print("Source postings:")

            for posting in postings.get(job_key, []):
                print(
                    posting["source"],
                    posting["source_board"],
                    posting["source_job_id"],
                    posting["posting_url"]
                )

        print("-" * 60)


# Validate staging relationships and source identities.
def validate_database_tables(
    tables,
    review,
    allow_identity_review=False,
):
    for table_name, records in tables.items():
        expected = set(STAGING_COLUMNS[table_name])

        for record in records:
            if set(record) != expected:
                raise ValueError(
                    f"Invalid columns in {table_name}"
                )

    company_keys = {
        row["company_key"]
        for row in tables["company_dim"]
    }

    job_keys = [
        row["job_record_key"]
        for row in tables["job_postings_fact"]
    ]

    skill_keys = {
        row["skill_key"]
        for row in tables["skills_dim"]
    }

    job_key_set = set(job_keys)

    if len(job_keys) != len(job_key_set):
        raise ValueError("Duplicate job records")

    for row in tables["job_postings_fact"]:
        if row["company_key"] not in company_keys:
            raise ValueError("Missing company reference")

    authorization_keys = [
        row["job_record_key"]
        for row in tables["job_authorization"]
    ]

    if (
        len(authorization_keys) != len(set(authorization_keys))
        or set(authorization_keys) != job_key_set
    ):
        raise ValueError(
            "Invalid authorization relationships"
        )

    relationships = set()

    for row in tables["skills_job_dim"]:
        key = row["job_record_key"]
        skill = row["skill_key"]

        if key not in job_key_set:
            raise ValueError(
                "Missing job reference in skills_job_dim"
            )

        if skill not in skill_keys:
            raise ValueError("Missing skill reference")

        pair = (key, skill)

        if pair in relationships:
            raise ValueError(
                "Duplicate job-skill relationship"
            )

        relationships.add(pair)

    posting_identities = set()
    duplicates = 0

    for row in tables["job_source_postings"]:
        if row["job_record_key"] not in job_key_set:
            raise ValueError(
                "Missing source posting job reference"
            )

        identity = (
            row["source"],
            row["source_board"],
            row["source_job_id"],
        )

        if identity in posting_identities:
            duplicates += 1

        posting_identities.add(identity)

    if duplicates and not allow_identity_review:
        raise ValueError(
            f"Duplicate source posting identities: {duplicates}"
        )

    missing = review["jobs_without_source_identity"]
    conflicts = review["jobs_with_source_conflicts"]

    if missing and not allow_identity_review:
        raise ValueError(
            f"Jobs without source identity: {len(missing)}"
        )

    if conflicts and not allow_identity_review:
        raise ValueError(
            f"Conflicting source identities: {len(conflicts)}"
        )

    return {
        "duplicate_source_identities": duplicates,
        "identity_conflicts": len(conflicts),
        "missing_source_identities": len(missing),
    }



# Final summary

def show_summary(
    tables,
    transformed,
    excluded,
    review,
    report,
    validation,
):
    staged_keys = {
        row["job_record_key"]
        for row in tables["job_postings_fact"]
    }

    selected = [
        row for row in transformed
        if row["job_record_key"] in staged_keys
    ]

    selection = report.get("selection", {})

    def section(name):
        print(f"\n{name}")
        print("=" * 60)

    def metric(name, value):
        if isinstance(value, int):
            value = f"{value:,}"

        print(f"{name:<38} {value}")

    availability_counts = Counter(
        row["job_status"]
        for row in selected
    )

    employment_counts = Counter(
        row["employment_type"]
        for row in selected
    )

    missing_matches = sum(
        not row.get("_availability_matched", False)
        for row in selected
    )

    total_missing_matches = sum(
        not row.get("_availability_matched", False)
        for row in transformed
    )

    job_keys = [
        row["job_record_key"]
        for row in transformed
    ]

    duplicate_jobs = (
        len(job_keys) - len(set(job_keys))
    )

    missing_descriptions = sum(
        not row.get("job_description")
        for row in selected
    )

    unverified_locations = sum(
        row["location_status"] == "unverified"
        for row in selected
    )

    total_missing_descriptions = sum(
        not row.get("job_description")
        for row in transformed
    )

    total_unverified_locations = sum(
        row["location_status"] == "unverified"
        for row in transformed
    )

    identity_conflicts = validation[
        "identity_conflicts"
    ]

    duplicate_source_identities = validation[
        "duplicate_source_identities"
    ]

    missing_source_identities = validation[
        "missing_source_identities"
    ]

    section("TRANSFORMATION SUMMARY")

    failures = report.get("transformation_failures", 0)

    metric("Input jobs:", len(transformed) + excluded + failures)
    metric("Successfully transformed:", len(transformed))
    metric("Non-job listings:", excluded)
    metric("Transformation failures:", failures)

    for reason, count in sorted(
        report.get("failure_reasons", {}).items()
    ):
        metric("  " + reason + ":", count)

    section("JOB SELECTION")

    metric("Accepted:", selection.get("keep", 0))
    metric("Excluded:", selection.get("exclude", 0))
    metric("Under review:", selection.get("review", 0))

    section("SELECTION REASONS")

    reasons = {
        key: value
        for key, value in selection.items()
        if key not in ("keep", "exclude", "review")
    }

    if reasons:
        for reason, count in sorted(reasons.items()):
            label = reason.replace("_", " ").capitalize()
            metric(label + ":", count)
    else:
        print("No exclusion or review reasons.")

    section("JOB AVAILABILITY - STAGED")

    for status in ("active", "closed", "unknown"):
        metric(
            status.capitalize() + ":",
            availability_counts[status],
        )

    metric(
        "Missing availability matches:",
        missing_matches,
    )

    metric(
        "Missing matches before filtering:",
        total_missing_matches,
    )

    section("EMPLOYMENT TYPE - STAGED")

    for employment_type in (
        "full_time",
        "part_time",
        "contract",
        "internship",
        "temporary",
        "unknown",
    ):
        label = employment_type.replace("_", " ").capitalize()

        metric(
            label + ":",
            employment_counts[employment_type],
        )

    section("WORK AUTHORIZATION - STAGED")

    for field in AUTH_FIELDS + ("employer_everify",):

        counts = Counter(
            str(row[field])
            for row in selected
        )

        print(f"\n{field.replace('_', ' ').upper()}")

        for status, count in sorted(counts.items()):
            metric(
                "  " + status.replace("_", " ").capitalize() + ":",
                count,
            )

    section("DATA QUALITY - BEFORE FILTERING")

    metric(
        "Duplicate job identifiers:",
        duplicate_jobs,
    )

    metric(
        "Missing descriptions:",
        total_missing_descriptions,
    )

    metric(
        "Unverified locations:",
        total_unverified_locations,
    )

    section("DATA QUALITY - STAGED")

    metric(
        "Duplicate source identities:",
        duplicate_source_identities,
    )

    metric(
        "Identity conflicts:",
        identity_conflicts,
    )

    metric(
        "Missing source identities:",
        missing_source_identities,
    )

    metric(
        "Missing descriptions:",
        missing_descriptions,
    )

    metric(
        "Unverified locations:",
        unverified_locations,
    )

    section("PREPARED DATABASE TABLES")

    for name, rows in tables.items():
        metric(name + ":", len(rows))

    validation_passed = all(
        value == 0
        for value in (
            duplicate_jobs,
            duplicate_source_identities,
            identity_conflicts,
            missing_source_identities,
        )
    )

    ready = (
        validation_passed
        and len(selected) > 0
        and missing_matches == 0
        and missing_descriptions == 0
        and unverified_locations == 0
    )

    section("FINAL SUMMARY")

    metric(
        "Total jobs ready to load:",
        len(selected) if ready else 0,
    )

    metric(
        "Validation:",
        "PASSED" if validation_passed else "REVIEW REQUIRED",
    )

    metric(
        "Ready for PostgreSQL:",
        "YES" if ready else "NO",
    )

    print("=" * 60)
def validate_and_quarantine(original, transformed):
    if len(original) != len(transformed):
        raise ValueError("Job count mismatch")

    ids = [
        row["job_record_key"]
        for row in transformed
    ]

    if len(ids) != len(set(ids)):
        raise ValueError("Duplicate job identifiers")

    accepted_original = []
    accepted_transformed = []
    rejected = []

    for record, row in zip(original, transformed):

        try:
            validate_jobs([record], [row])

        except ValueError as error:
            rejected.append({
                "source": record.get("source"),
                "job_record_key": row.get("job_record_key"),
                "job_title": row.get("job_title"),
                "reason": str(error),
                "record": record,
            })

            continue

        accepted_original.append(record)
        accepted_transformed.append(row)

    review_file = (
        ROOT
        / "data/processed/transformation_review.json"
    )

    review_file.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    temp_file = review_file.with_suffix(".tmp")

    with temp_file.open(
        "w", encoding="utf-8"
    ) as file:

        json.dump(
            rejected,
            file,
            indent=2,
            ensure_ascii=False,
        )

    temp_file.replace(review_file)

    return (
        accepted_original,
        accepted_transformed,
        rejected,
    )


def main():
    with JOBS_FILE.open(encoding="utf-8") as file:
        raw_jobs = json.load(file)

    if not isinstance(raw_jobs, list):
        raise ValueError("Expected a JSON list")

    with redirect_stdout(io.StringIO()):
        test_examples()
        test_known_statements()

    historical = load_reference(
        HISTORY_FILE,
        "job_title",
        "proposed_job_title_short",
        "mapping_status",
    )

    aliases = load_reference(
        ALIAS_FILE,
        "alias",
        "occupation",
    )

    title_rows = transform_job_titles(
        raw_jobs,
        historical,
        aliases,
    )

    if len(raw_jobs) != len(title_rows):
        raise ValueError("Job title count mismatch")

    with redirect_stdout(io.StringIO()):
        validate_titles(raw_jobs, title_rows)

    valid_pairs = [
        (record, title)
        for record, title in zip(raw_jobs, title_rows)
        if not title["_not_job_listing"]
    ]

    valid_raw_jobs = [
        record
        for record, title in valid_pairs
    ]

    valid_titles = [
        title
        for record, title in valid_pairs
    ]

    transformed = transform_jobs(
        valid_raw_jobs,
        valid_titles,
    )

    excluded = len(raw_jobs) - len(valid_raw_jobs)

    (
        valid_raw_jobs,
        transformed,
        rejected,
    ) = validate_and_quarantine(
        valid_raw_jobs,
        transformed,
    )

    validate_jobs(
        valid_raw_jobs,
        transformed,
    )

    report = {
        "transformation_failures": len(rejected),
        "failure_reasons": dict(
            Counter(
                item["reason"]
                for item in rejected
            )
        ),
    }

    tables, review = prepare_database_tables(
        valid_raw_jobs,
        transformed,
        report,
    )

    validation = validate_database_tables(
        tables,
        review,
        allow_identity_review=True,
    )


    show_summary(
        tables,
        transformed,
        excluded,
        review,
        report,
        validation,
    )

    return tables, review


if __name__ == "__main__":
    prepared_tables, review_results = main()

