
import csv
import json
import re
import unicodedata
from pathlib import Path
from collections import Counter


ROOT = Path(__file__).resolve().parents[1]

INPUT_FILE = ROOT / "data/processed/deduplicated_jobs.json"
HISTORY_FILE = ROOT / "data/reference/job_title_mapping_full_review.csv"
ALIAS_FILE = ROOT / "data/reference/job_title_mapping.csv"


def get_original_title(record):
    if not isinstance(record, dict):
        return None

    candidates = [record.get("job"), record]

    for source in record.get("source_records") or []:
        if isinstance(source, dict):
            candidates.extend((source.get("job"), source))

    for candidate in candidates:
        if not isinstance(candidate, dict):
            continue

        for field in ("title", "text", "job_title"):
            value = candidate.get(field)

            if isinstance(value, dict):
                if value.get("state") not in (
                    None, "known", "derived"
                ):
                    continue
                value = value.get("value")

            if isinstance(value, str) and value.strip():
                return value.strip()

    return None


def normalize_words(value):
    if not isinstance(value, str):
        return ""

    value = unicodedata.normalize("NFKD", value)
    value = "".join(
        char for char in value
        if not unicodedata.combining(char)
    )

    value = value.replace("–", "-").replace("—", "-")
    value = value.replace("&", " and ")

    replacements = [
        (r"\bSr\.?\b", "Senior"),
        (r"\bJr\.?\b", "Junior"),
        (r"\bFull\s*-\s*Stack\b", "Full Stack"),
        (r"\bFront\s*-\s*End\b", "Front End"),
        (r"\bBack\s*-\s*End\b", "Back End"),
    ]

    for pattern, replacement in replacements:
        value = re.sub(pattern, replacement, value, flags=re.I)

    value = re.sub(r"[^A-Za-z0-9]+", " ", value)
    return " ".join(value.split())


def match_key(value):
    return normalize_words(value).casefold()


def load_reference(
    path,
    source_column,
    target_column,
    status_column=None
):
    mappings = {}
    conflicts = set()

    with path.open(encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file)

        for row in reader:
            if status_column:
                status = (
                    row.get(status_column) or ""
                ).strip().lower()

                if status == "review_needed":
                    continue

            original = (row.get(source_column) or "").strip()
            target = (row.get(target_column) or "").strip()

            if not original or not target:
                continue

            key = match_key(original)

            if key in mappings and mappings[key] != target:
                conflicts.add(key)
            else:
                mappings[key] = target

    for key in conflicts:
        mappings.pop(key, None)

    return mappings


OCCUPATIONS = [
    ("Full Stack Engineer", "Full Stack Engineer"),
    ("Front End Engineer", "Front End Engineer"),
    ("Back End Engineer", "Back End Engineer"),
    ("Machine Learning Engineer", "Machine Learning Engineer"),
    ("Data Platform Engineer", "Data Platform Engineer"),
    ("Data Engineer", "Data Engineer"),
    ("Software Engineer", "Software Engineer"),
    ("AI Engineer", "AI Engineer"),
    ("Cloud Engineer", "Cloud Engineer"),
    ("DevOps Engineer", "DevOps Engineer"),
    ("Security Engineer", "Security Engineer"),
    ("Network Engineer", "Network Engineer"),
    ("Systems Engineer", "Systems Engineer"),
    ("Hardware Test Engineer", "Hardware Test Engineer"),
    ("QA Engineer", "QA Engineer"),
    ("Quality Assurance Engineer", "Quality Assurance Engineer"),
    ("Staff Engineer", "Staff Engineer"),
    ("Data Scientist", "Data Scientist"),
    ("Data Science", "Data Scientist"),
    ("Data Analyst", "Data Analyst"),
    ("Data Analysis", "Data Analyst"),
    ("Business Analyst", "Business Analyst"),
    ("Financial Analyst", "Financial Analyst"),
    ("Product Manager", "Product Manager"),
    ("Product Management", "Product Manager"),
    ("Project Manager", "Project Manager"),
    ("Project Management", "Project Manager"),
    ("Program Manager", "Program Manager"),
    ("Program Management", "Program Manager"),
    ("Product Designer", "Product Designer"),
    ("Product Design", "Product Designer"),
    ("UX Designer", "UX Designer"),
    ("UI Designer", "UI Designer"),
    ("Database Administrator", "Database Administrator"),
    ("Database Developer", "Database Developer"),
    ("Systems Administrator", "Systems Administrator"),
    ("Software Developer", "Software Developer"),
    ("Cybersecurity Specialist", "Cybersecurity Specialist"),
    (
        "Business Development Representative",
        "Business Development Representative"
    ),
    ("Business Development Manager", "Business Development Manager"),
    ("Account Executive", "Account Executive"),
    ("Administrative Assistant", "Administrative Assistant"),
    ("Executive Assistant", "Executive Assistant"),
    ("Solutions Consultant", "Solutions Consultant"),
    ("Technical Consultant", "Technical Consultant"),
    ("Recruiter", "Recruiter"),
    ("Branch Ambassador", "Branch Ambassador"),
    ("Compliance Tester", "Compliance Tester"),
    ("Risk Manager", "Risk Manager"),
]


# Remove work-arrangement labels before detecting occupations.
def remove_work_mode_prefix(value):
    if not isinstance(value, str):
        return value

    return re.sub(
        r"^\s*(?:work[ -]+from[ -]+home|fully[ -]+remote|"
        r"remote|hybrid|on[ -]?site|in[ -]?office)"
        r"\s*[-–—:|]\s*",
        "",
        value,
        flags=re.I,
    ).strip()


def standardize_short_title(value):
    if not value:
        return None, False

    value = remove_work_mode_prefix(value)
    text = normalize_words(value)

    if not text:
        return None, False

    management_rules = [
        (
            r"\bSenior Manager Product Management\b",
            "Senior Product Manager"
        ),
        (
            r"\bManager Product Management\b",
            "Product Manager"
        ),
        (
            r"\bSenior Manager Product Manager\b",
            "Senior Product Manager"
        ),
        (
            r"\bManager Product Manager\b",
            "Product Manager"
        ),
        (
            r"\bSenior Manager Data Scientist\b",
            "Senior Data Science Manager"
        ),
        (
            r"\bManager Data Scientist\b",
            "Data Science Manager"
        ),
        (
            r"\bSenior Manager Data Science\b",
            "Senior Data Science Manager"
        ),
        (
            r"\bManager Data Science\b",
            "Data Science Manager"
        ),
        (
            r"\bSenior Manager Data Analytics\b",
            "Senior Data Analytics Manager"
        ),
        (
            r"\bManager Data Analytics\b",
            "Data Analytics Manager"
        ),
        (
            r"\bManager Data Analysis\b",
            "Data Analysis Manager"
        ),
        (
            r"\bManager Financial Planning and Analysis\b",
            "Financial Planning and Analysis Manager"
        ),
        (
            r"\bDirector Product Management\b",
            "Director Product Manager"
        ),
    ]

    for pattern, replacement in management_rules:
        if re.search(pattern, text, flags=re.I):
            return replacement, True

    for search_name, standard_name in OCCUPATIONS:
        pattern = r"\b" + re.escape(search_name) + r"\b"
        match = re.search(pattern, text, flags=re.I)

        if not match:
            continue

        before = text[:match.start()].strip()
        after = text[match.end():].strip()

        before = re.sub(
            r"\b(?:Senior |Principal )?Associate\b",
            "",
            before,
            flags=re.I
        ).strip()

        level = ""

        levels = [
            ("Senior Staff", r"\bSenior Staff\b"),
            ("Principal", r"\bPrincipal\b"),
            ("Senior", r"\bSenior\b"),
            ("Junior", r"\bJunior\b"),
            ("Staff", r"\bStaff\b"),
            ("Lead", r"\bLead\b"),
            ("Director", r"\bDirector\b"),
        ]

        for name, pattern in levels:
            if re.search(pattern, before, flags=re.I):
                level = name
                break

        result = f"{level} {standard_name}".strip()

        if result == "Staff Staff Engineer":
            result = "Staff Engineer"

        if "Engineer" in standard_name:
            number = re.match(r"([1-9])\b", after)

            if number:
                result += " " + number.group(1)

        if re.search(
            r"\b(?:Intern|Internship)\b",
            text,
            flags=re.I
        ):
            if not result.endswith("Intern"):
                result += " Intern"

        return result, True

    # Preserve unfamiliar occupations instead of rejecting them.
    fallback = re.sub(r"\([^)]*\)", "", value)
    parts = re.split(
        r"\s+[-–—]\s+",
        fallback,
        maxsplit=1
    )

    if len(parts) == 2 and re.fullmatch(
        r"(?:Work From Home|Remote|Hybrid|Onsite|On Site)",
        parts[0].strip(),
        flags=re.I
    ):
        fallback = parts[1]
    else:
        fallback = parts[0]

    fallback = normalize_words(fallback)

    return fallback or None, False


def correct_occupation(original, short_title):
    if not original or not short_title:
        return short_title

    title = normalize_words(original)

    manager_rules = [
        (
            r"^Manager Corporate Accounting\b",
            "Corporate Accounting Manager"
        ),
        (
            r"^Senior Manager Accounting\b",
            "Senior Accounting Manager"
        ),
        (
            r"^Manager Accounting\b",
            "Accounting Manager"
        ),
        (
            r"^Manager of Financial Reporting and Technical Accounting\b",
            "Financial Reporting and Technical Accounting Manager"
        ),
        (
            r"^Senior Manager Product Management\b",
            "Senior Product Manager"
        ),
        (
            r"^Manager Product Management\b",
            "Product Manager"
        ),
        (
            r"^Manager Product Manager\b",
            "Product Manager"
        ),
        (
            r"^Senior Manager Data Scientist\b",
            "Senior Data Science Manager"
        ),
        (
            r"^Manager Data Scientist\b",
            "Data Science Manager"
        ),
        (
            r"^Senior Manager Data Science\b",
            "Senior Data Science Manager"
        ),
        (
            r"^Manager Data Science\b",
            "Data Science Manager"
        ),
        (
            r"^Senior Manager Data Analytics\b",
            "Senior Data Analytics Manager"
        ),
        (
            r"^Manager Data Analytics\b",
            "Data Analytics Manager"
        ),
    ]

    for pattern, replacement in manager_rules:
        if re.search(pattern, title, flags=re.I):
            return replacement

    engineering_roles = [
        "Network Security Engineer",
        "Cloud Systems Engineer",
        "Embedded Software Engineer",
        "Data Platform Engineer",
        "Machine Learning Engineer",
        "Full Stack Engineer",
        "Front End Engineer",
        "Back End Engineer",
    ]

    for role in engineering_roles:
        match = re.search(
            r"\b" + re.escape(role) + r"\b",
            title,
            flags=re.I
        )

        if not match:
            continue

        before = title[:match.start()]
        after = title[match.end():].strip()

        level = ""

        for prefix in [
            "Senior Staff",
            "Principal",
            "Senior",
            "Junior",
            "Staff",
            "Lead",
        ]:
            if re.search(
                r"\b" + re.escape(prefix) + r"\s*$",
                before,
                flags=re.I
            ):
                level = prefix
                break

        result = f"{level} {role}".strip()

        number = re.match(r"([1-9])\b", after)
        roman = re.match(r"(I|II|III|IV|V)\b", after)

        if number:
            result += " " + number.group(1)

        elif roman:
            result += " " + roman.group(1).upper()

        return result

    return short_title


def refine_occupation(original, short_title):
    if not original or not short_title:
        return short_title

    title = normalize_words(original)

    rules = [
        (
            r"^Director Business Crisis and Third Party Risk\b",
            "Director Third Party Risk"
        ),
        (
            r"^Director Risk Management\b",
            "Director Risk Management"
        ),
        (
            r"^Current Master s AI Engineering Internship Program\b",
            "AI Engineering Intern"
        ),
        (
            r"^Current PhD AI Engineering Internship Program\b",
            "AI Engineering Intern"
        ),
        (
            r"^Manager TMPM Process and Risk Operations Lead\b",
            "Risk Operations Manager"
        ),
        (
            r"^Business Director\b",
            "Business Director"
        ),
        (
            r"^Senior Manager BC and P Application Experience\b",
            "Senior Manager Application Experience"
        ),
        (
            r"^Referral and Lifecycle Marketing Lead\b",
            "Lifecycle Marketing Lead"
        ),
        (
            r"^Principal Associate Plan Management and Governance Compliance\b",
            "Governance Compliance Specialist"
        ),
        (
            r"^Senior Associate Special Projects Design\b",
            "Special Projects Designer"
        ),
        (
            r"^Enterprise Risk Organization Governance and Reporting Specialist\b",
            "Governance and Reporting Specialist"
        ),
        (
            r"^Senior Associate Travel Call Center Quality Operations\b",
            "Quality Operations Associate"
        ),
        (
            r"^Compliance Director\b",
            "Compliance Director"
        ),
        (
            r"^Principal Associate CMS Operations and Support Specialist\b",
            "CMS Operations Specialist"
        ),
        (
            r"^Lead Strategist Customer Success Strategy\b",
            "Lead Customer Success Strategist"
        ),
        (
            r"^Principal Associate Security Intelligence Analyst\b",
            "Security Intelligence Analyst"
        ),
        (
            r"^Inside Sales Representative\b",
            "Inside Sales Representative"
        ),
        (
            r"^Senior Manager Senior Business Counsel\b",
            "Senior Business Counsel"
        ),
        (
            r"^Senior Manager Senior Counsel\b",
            "Senior Counsel"
        ),
        (
            r"^Senior Business Manager\b",
            "Senior Business Manager"
        ),
        (
            r"^Business Manager\b",
            "Business Manager"
        ),
        (
            r"^Senior Business Analysis Manager\b",
            "Senior Business Analysis Manager"
        ),
        (
            r"^Business Analysis Manager\b",
            "Business Analysis Manager"
        ),
        (
            r"^Senior Associate Process Manager\b",
            "Process Manager"
        ),
        (
            r"^Principal Associate Process Manager\b",
            "Process Manager"
        ),
        (
            r"^Principal Associate Risk Specialist\b",
            "Risk Specialist"
        ),
        (
            r"^Principal Associate Risk Advisor\b",
            "Risk Advisor"
        ),
        (
            r"^Principal Associate Quantitative Analysis\b",
            "Quantitative Analyst"
        ),
        (
            r"^Director Agency Partnerships Ad Sales\b",
            "Director Agency Partnerships"
        ),
        (
            r"^Senior Director Client Development Ad Sales\b",
            "Senior Director Client Development"
        ),
        (
            r"^Director Client Development Ad Sales\b",
            "Director Client Development"
        ),
        (
            r"^Director AI Engineering\b",
            "Director AI Engineering"
        ),
        (
            r"^Senior Director Ad Tech Engineering\b",
            "Senior Director Advertising Technology Engineering"
        ),
        (
            r"^Senior Manager Brand Strategy\b",
            "Senior Brand Strategy Manager"
        ),
        (
            r"^Principal Auditor\b",
            "Principal Auditor"
        ),
        (
            r"^Senior Associate Loan Documentation and Closing Specialist\b",
            "Loan Documentation and Closing Specialist"
        ),
        (
            r"^Principal Associate Communications Multimedia Specialist\b",
            "Multimedia Specialist"
        ),
        (
            r"^Senior Associate Supplier Management\b",
            "Supplier Management Associate"
        ),
        (
            r"^Senior Associate Financial Planning and Analysis\b",
            "Financial Planning and Analysis Associate"
        ),
        (
            r"^Principal Associate Financial Planning and Analysis\b",
            "Financial Planning and Analysis Associate"
        ),
    ]

    for pattern, replacement in rules:
        if re.search(pattern, title, flags=re.I):
            return replacement

    return short_title


def finalize_short_title(original, short_title):
    if not original:
        return short_title, False

    original_clean = normalize_words(original).casefold()

    generic_titles = {
        "don t see a match apply here",
        "dont see a match apply here",
        "employment application",
        "general application",
        "general job application",
        "join our talent community",
        "join our talent network",
        "submit your resume",
    }

    if original_clean in generic_titles:
        return None, True

    if not short_title:
        return short_title, False

    short_title = re.sub(
        r"\bR\d{3,7}\b",
        "",
        short_title,
        flags=re.I
    )

    short_title = re.sub(
        r"\b(?:Remote Eligible|Work From Home|"
        r"Essential Onsite|Hybrid)\s*$",
        "",
        short_title,
        flags=re.I
    )

    short_title = re.sub(
        r"[^A-Za-z0-9]+",
        " ",
        short_title
    )

    short_title = " ".join(short_title.split())

    return short_title or None, False


def transform_job_titles(jobs, historical, aliases):
    transformed = []

    for job in jobs:
        if not isinstance(job, dict):
            raise ValueError("Invalid job record")

        original = get_original_title(job)
        key = match_key(original)

        mapped = None
        mapping_source = None

        if key:
            if key in historical:
                mapped = historical[key]
                mapping_source = "historical"

            elif key in aliases:
                mapped = aliases[key]
                mapping_source = "alias"

        source_title = mapped if mapped else original

        short_title, recognized = standardize_short_title(
            source_title
        )

        if not short_title and original:
            short_title, recognized = standardize_short_title(
                original
            )

        corrected = correct_occupation(
            original,
            short_title
        )

        refined = refine_occupation(
            original,
            corrected
        )

        if refined != short_title:
            recognized = True

        short_title = refined

        short_title, not_job_listing = finalize_short_title(
            original,
            short_title
        )

        if not_job_listing:
            status = "not_job_listing"

        elif not short_title:
            status = "missing"

        elif mapping_source:
            status = "mapped"

        elif recognized:
            status = "standardized"

        elif short_title != original:
            status = "format_cleaned"

        else:
            status = "original_preserved"

        record = job.copy()

        record["job_title"] = original
        record["job_title_short"] = short_title
        record["title_mapping_status"] = status
        record["_not_job_listing"] = not_job_listing
        record["_short_title_recognized"] = recognized

        transformed.append(record)

    return transformed


def validate_titles(original_jobs, transformed):
    if len(original_jobs) != len(transformed):
        raise ValueError(
            "Title transformation lost job records"
        )

    excluded = [
        row for row in transformed
        if row.get("_not_job_listing")
    ]

    missing = [
        row for row in transformed
        if not row.get("_not_job_listing")
        and not row.get("job_title_short")
    ]

    invalid = [
        row for row in transformed
        if row.get("job_title_short")
        and not re.fullmatch(
            r"[A-Za-z0-9]+(?: [A-Za-z0-9]+)*",
            row["job_title_short"]
        )
    ]

    long_titles = [
        row for row in transformed
        if row.get("job_title_short")
        and len(row["job_title_short"].split()) > 6
    ]

    unmapped = [
        row for row in transformed
        if not row.get("_not_job_listing")
        and not row.get("_short_title_recognized")
        and row.get("title_mapping_status") != "mapped"
    ]

    print("\nFINAL TITLE VALIDATION")
    print("=" * 60)

    print("Total records:", len(transformed))
    print("Non-job listings:", len(excluded))
    print("Missing short titles (review):", len(missing))
    print("Invalid short titles (review):", len(invalid))
    print("Titles longer than 6 words:", len(long_titles))
    print("Unrecognized, unmapped titles:", len(unmapped))

    for row in (missing + invalid)[:15]:
        print(
            "Needs review:",
            row.get("source"),
            row.get("job_id"),
            repr(row.get("job_title"))
        )

    return {
        "missing": len(missing),
        "invalid": len(invalid),
        "long": len(long_titles),
        "unrecognized": len(unmapped),
        "non_job_listings": len(excluded),
    }


def test_examples():
    examples = {
        "Staff Full-Stack Engineer (Director - IC)":
            "Staff Full Stack Engineer",

        "Senior Staff Full-Stack Engineer (Sr. Director - IC)":
            "Senior Staff Full Stack Engineer",

        "Senior Administrative Assistant (Administrative Support Assistant III)":
            "Senior Administrative Assistant",

        "Product Designer, Principal Associate Level":
            "Product Designer",

        "Manager, Data Scientist - Alternative Data Strategy":
            "Data Science Manager",

        "Senior Manager, Product Management - Business Cards":
            "Senior Product Manager",

        "Full-Stack Engineer 5 (Java, AWS, Kafka)":
            "Full Stack Engineer 5",

        "University, Data Engineer":
            "Data Engineer",

        "Work From Home - Customer Care Coordinator":
            "Customer Care Coordinator",

        "Remote - Data Analyst":
            "Data Analyst",

        "Hybrid - Software Engineer":
            "Software Engineer",

        "Senior Data Engineer - Remote":
            "Senior Data Engineer",
    }

    for original, expected in examples.items():
        actual, _ = standardize_short_title(original)

        assert actual == expected, (
            f"\nOriginal: {original}"
            f"\nExpected: {expected}"
            f"\nActual: {actual}"
        )

    source_cases = [
        (
            {"job": {"text": "Data Engineer"}},
            "Data Engineer"
        ),
        (
            {
                "job": {},
                "source_records": [
                    {
                        "job": {
                            "title": "Database Administrator"
                        }
                    }
                ]
            },
            "Database Administrator"
        ),
        (
            {
                "job": {
                    "title": {
                        "state": "unknown",
                        "value": "bad"
                    }
                },
                "source_records": [
                    {
                        "job": {
                            "text": "Data Analyst"
                        }
                    }
                ]
            },
            "Data Analyst"
        ),
    ]

    for record, expected in source_cases:
        assert get_original_title(record) == expected

    print("Standardization example tests: PASSED")


def main():
    historical = load_reference(
        HISTORY_FILE,
        "job_title",
        "proposed_job_title_short",
        "mapping_status"
    )

    aliases = load_reference(
        ALIAS_FILE,
        "alias",
        "occupation"
    )

    with INPUT_FILE.open(encoding="utf-8") as file:
        jobs = json.load(file)

    if not isinstance(jobs, list):
        raise ValueError("Expected a list of jobs")

    test_examples()

    transformed = transform_job_titles(
        jobs,
        historical,
        aliases
    )

    print("\nJOB TITLE TRANSFORMATION")
    print("Input jobs:", len(jobs))
    print("Transformed jobs:", len(transformed))
    print("Historical mappings:", len(historical))
    print("Alias mappings:", len(aliases))

    counts = Counter(
        job["title_mapping_status"]
        for job in transformed
    )

    for status, count in sorted(counts.items()):
        print(f"{status}: {count}")

    validate_titles(jobs, transformed)

    return transformed


if __name__ == "__main__":
    transformed_jobs = main()
