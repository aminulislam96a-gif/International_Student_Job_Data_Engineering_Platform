
import importlib
import json
import os
import re
from pathlib import Path
from collections import defaultdict
from contextlib import redirect_stdout
from html import unescape
from io import StringIO
from urllib.parse import urlsplit
from urllib.parse import urlparse


ROOT = Path(__file__).resolve().parents[1]
OUTPUT_FILE = ROOT / "data" / "processed" / "deduplicated_jobs.json"

SOURCES = ["headcount", "lever", "ashby", "greenhouse"]

SOURCE_PRIORITY = {
    "greenhouse": 0,
    "lever": 1,
    "ashby": 2,
    "headcount": 3,
}


def get_value(value):
    if isinstance(value, dict) and "state" in value:
        if value.get("state") not in ("known", "derived"):
            return None
        return value.get("value")

    return value


def get_id(value):
    value = get_value(value)

    if value is None or isinstance(value, bool):
        return ""

    return str(value).strip()


def clean(value):
    value = get_value(value)

    if value is None:
        return ""

    text = unescape(str(value)).lower()
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"[^a-z0-9]+", " ", text)

    return " ".join(text.split())


def company_name(value):
    endings = {
        "inc", "llc", "ltd", "corp",
        "corporation", "incorporated",
    }

    return " ".join(
        word for word in clean(value).split()
        if word not in endings
    )


# Identify original ATS jobs from their URLs.
def ats_id(url):
    url = get_value(url)

    if not isinstance(url, str):
        return None

    parsed = urlparse(url.strip())
    domain = (parsed.hostname or "").lower().removeprefix("www.")
    parts = parsed.path.strip("/").split("/")

    if domain in (
        "boards.greenhouse.io",
        "job-boards.greenhouse.io",
    ):
        if (
            len(parts) >= 3
            and parts[1].lower() == "jobs"
            and parts[2].isdigit()
        ):
            return (
                "greenhouse",
                parts[0].lower(),
                parts[2],
            )

    if domain == "jobs.lever.co":
        if len(parts) >= 2 and parts[0] and parts[1]:
            return (
                "lever",
                parts[0].lower(),
                parts[1].lower(),
            )

    if domain == "jobs.ashbyhq.com":
        if len(parts) >= 2 and parts[0] and parts[1]:
            return (
                "ashby",
                parts[0].lower(),
                parts[1].lower(),
            )

    if domain == "careers.mars.com":
        for index, part in enumerate(parts):
            if part.lower() != "job":
                continue

            if index + 1 >= len(parts):
                continue

            posting_id = parts[index + 1].lower()

            if re.fullmatch(r"r\d+", posting_id):
                return (
                    "phenom",
                    "careers.mars.com",
                    posting_id,
                )

    return None


def job_urls(job, source):
    if source == "greenhouse":
        return [job.get("absolute_url")]

    if source == "lever":
        return [
            job.get("hostedUrl"),
            job.get("applyUrl"),
        ]

    if source == "ashby":
        return [
            job.get("jobUrl"),
            job.get("applyUrl"),
        ]

    urls = []

    for field in ("job_url", "posting_url", "url"):
        urls.append(job.get(field))

    for posting in get_value(job.get("postings")) or []:
        if not isinstance(posting, dict):
            continue

        urls.extend([
            posting.get("posting_url"),
            posting.get("application_url"),
        ])

    return urls


def posting_ids(job):
    ids = set()

    for posting in get_value(job.get("postings")) or []:

        if not isinstance(posting, dict):
            continue

        source = get_id(
            posting.get("source")
        ).lower()

        posting_id = get_id(
            posting.get("source_posting_id")
        )

        board = get_id(
            posting.get("source_board")
        ).lower()

        url = get_id(
            posting.get("posting_url")
        ) or get_id(
            posting.get("application_url")
        )

        if not board and url:
            try:
                board = (
                    urlsplit(url).hostname or ""
                ).lower()
            except ValueError:
                continue

        if source and board and posting_id:
            ids.add((
                source,
                board,
                posting_id,
            ))

    return ids


def get_board(job, source):
    for url in job_urls(job, source):
        identity = ats_id(url)

        if identity and identity[0] == source:
            return identity[1]

    return ""


def prepare_job(job, source):
    if not isinstance(job, dict):
        raise ValueError(f"Invalid {source} job record")

    if source == "headcount":
        company = job.get("employer_name")
        job_id = job.get("job_id")
        title = job.get("title")
        description = job.get("description")

        locations = []

        for item in get_value(job.get("locations")) or []:
            location = get_value(item)

            if isinstance(location, dict):
                locations.extend([
                    location.get("name"),
                    location.get("city"),
                    location.get("region"),
                ])

            else:
                locations.append(location)

    elif source == "lever":
        company = get_board(job, source)
        job_id = job.get("id")
        title = job.get("text")
        description = (
            job.get("descriptionPlain")
            or job.get("description")
        )

        categories = job.get("categories") or {}
        locations = []

        if isinstance(categories, dict):
            locations.append(categories.get("location"))
            locations.extend(categories.get("allLocations") or [])

        locations.append(job.get("location"))

    elif source == "ashby":
        company = get_board(job, source)
        job_id = job.get("id")
        title = job.get("title")
        description = job.get("descriptionPlain")

        locations = [job.get("location")]

        for item in job.get("secondaryLocations") or []:
            if isinstance(item, dict):
                locations.append(item.get("location"))

    elif source == "greenhouse":
        company = job.get("company_name")
        job_id = job.get("id")
        title = job.get("title")
        description = job.get("content")

        location = job.get("location") or {}

        if isinstance(location, dict):
            locations = [location.get("name")]
        else:
            locations = [location]

    else:
        raise ValueError(f"Unknown job source: {source}")

    job_id = get_id(job_id)

    if not job_id:
        raise ValueError(f"{source}: Missing job ID")

    identities = set()

    for url in job_urls(job, source):
        identity = ats_id(url)

        if identity:
            identities.add(identity)

    return {
        "source": source,
        "job_id": job_id,
        "job": job,
        "company": company_name(company),
        "title": clean(title),
        "description": clean(description)[:3000],
        "locations": sorted({
            clean(item)
            for item in locations
            if clean(item)
        }),
        "identities": sorted(identities),
        "source_posting_ids": sorted(
            posting_ids(job)
            if source == "headcount"
            else set()
        ),
    }


# Read accepted records from the four inspectors.
def load_jobs():
    jobs = []

    print("\nDEDUPLICATION SUMMARY")
    print("=" * 60)
    print("SOURCE RECORDS")

    for source in SOURCES:
        module = importlib.import_module(
            f"inspect_{source}"
        )

        inspector = getattr(module, "inspect", None)

        if not callable(inspector):
            raise RuntimeError(
                f"Inspection function missing: {source}"
            )

        with redirect_stdout(StringIO()):
            result = inspector()

        if (
            not isinstance(result, tuple)
            or len(result) != 2
        ):
            raise ValueError(
                f"{source}: Invalid inspection result"
            )

        accepted, review = result

        if not isinstance(accepted, list):
            raise ValueError(
                f"{source}: Accepted jobs must be a list"
            )

        if not isinstance(review, list):
            raise ValueError(
                f"{source}: Review jobs must be a list"
            )
        print(
            f"{source.capitalize() + ':':<38} "
            f"{len(accepted):,}"
        )

        for job in accepted:
            jobs.append(prepare_job(job, source))

    return jobs


def source_key(record):
    source = record["source"]
    job_id = record["job_id"]

    if source == "headcount":
        return ("headcount", job_id)

    board = get_board(record["job"], source)

    if not board:
        raise ValueError(
            f"Missing {source} board for job {job_id}"
        )

    return (source, board, job_id.lower())


def record_sort_key(record):
    return (
        SOURCE_PRIORITY[record["source"]],
        record["source"],
        get_board(record["job"], record["source"]),
        record["job_id"].lower(),
    )


def identity_keys(record):
    keys = {
        ("source",) + source_key(record)
    }

    for identity in record["identities"]:
        keys.add(
            ("ats",) + tuple(identity)
        )

    if record["source"] == "headcount":

        for source, board, posting_id in posting_ids(
            record["job"]
        ):

            if record["company"]:
                keys.add((
                    "posting",
                    source,
                    board,
                    posting_id,
                    record["company"],
                ))

    return sorted(keys)


# Remove repeated source records without dropping distinct sources.
def combine_jobs(jobs):
    combined = {}

    for record in jobs:
        key = source_key(record)

        if key in combined:
            previous = combined[key]

            if previous["job"] != record["job"]:
                raise ValueError(
                    f"Conflicting records for source identity: {key}"
                )

            continue

        combined[key] = record

    return [
        combined[key]
        for key in sorted(combined)
    ]


def posting_sort_key(posting):
    return (
        get_id(posting.get("source")).lower(),
        get_id(posting.get("source_posting_id")).lower(),
        get_id(posting.get("posting_url")),
        get_id(posting.get("application_url")),
    )



def collect_postings(records):
    postings = {}
    repeated = 0
    different_versions = 0

    for record in records:
        if record["source"] != "headcount":
            continue

        raw_postings = get_value(
            record["job"].get("postings")
        ) or []

        if not isinstance(raw_postings, list):
            raise ValueError("Invalid Headcount postings list")

        for posting in raw_postings:
            if not isinstance(posting, dict):
                raise ValueError("Invalid Headcount posting record")

            key = posting_sort_key(posting)

            if not any(key):
                raise ValueError(
                    "Headcount posting has no usable identity"
                )

            if key not in postings:
                postings[key] = posting
                continue

            repeated += 1
            previous = postings[key]

            if previous == posting:
                continue

            different_versions += 1

            # Prefer an explicitly listed posting.
            def posting_rank(item):
                status = str(
                    get_value(item.get("posting_status")) or ""
                ).strip().lower()

                listed = int(status == "listed")

                populated = sum(
                    value not in (None, "", [], {})
                    for value in item.values()
                )

                stable = json.dumps(
                    item,
                    sort_keys=True,
                    ensure_ascii=False
                )

                return listed, populated, stable

            if posting_rank(posting) > posting_rank(previous):
                postings[key] = posting

    return [
        postings[key]
        for key in sorted(postings)
    ]



# Match strong identities and build unique job groups.
def deduplicate(jobs):
    parent = list(range(len(jobs)))

    def find(index):
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]

        return index

    def merge(first, second):
        first = find(first)
        second = find(second)

        if first == second:
            return

        # Deterministic grouping.
        if first < second:
            parent[second] = first
        else:
            parent[first] = second

    seen = {}

    for index, record in enumerate(jobs):
        for key in identity_keys(record):
            if key in seen:
                merge(index, seen[key])
            else:
                seen[key] = index

    groups = defaultdict(list)

    for index, record in enumerate(jobs):
        groups[find(index)].append(record)

    unique = []
    confirmed = []

    for group in groups.values():
        group.sort(key=record_sort_key)

        if len(group) > 1:
            confirmed.append(group)

        best = group[0]
        postings = collect_postings(group)

        record = dict(best)
        record["sources"] = [
            (item["source"], item["job_id"])
            for item in group
        ]
        record["source_records"] = group
        record["all_source_postings"] = postings

        # Preserve every original posting when Headcount is primary.
        if best["source"] == "headcount" and postings:
            record["job"] = dict(best["job"])
            record["job"]["postings"] = postings

        unique.append(record)

    unique.sort(
        key=lambda record: (
            record_sort_key(record),
            tuple(
                (item["source"], item["job_id"])
                for item in record["source_records"]
            ),
        )
    )

    confirmed.sort(
        key=lambda group: record_sort_key(group[0])
    )

    return unique, confirmed


# Validate all source identities before saving.
def validate_results(original, unique):
    original_keys = {
        source_key(record)
        for record in original
    }

    output_keys = set()
    output_identities = {}

    for record in unique:
        sources = record.get("source_records")

        if not isinstance(sources, list) or not sources:
            raise ValueError("Missing source records")

        if len(record["sources"]) != len(sources):
            raise ValueError("Source count mismatch")

        for item in sources:
            key = source_key(item)

            if key in output_keys:
                raise ValueError(
                    f"Source record appears in multiple jobs: {key}"
                )

            output_keys.add(key)

        for item in sources:
            for identity in identity_keys(item):
                previous = output_identities.get(identity)

                if previous is not None and previous != record_sort_key(record):
                    raise ValueError(
                        f"Identity assigned to multiple jobs: {identity}"
                    )

                output_identities[identity] = record_sort_key(record)

    if original_keys != output_keys:
        missing = original_keys - output_keys
        extra = output_keys - original_keys

        raise ValueError(
            f"Deduplication lost or added source records. "
            f"Missing: {len(missing)}, Extra: {len(extra)}"
        )

    if len(original_keys) != len(original):
        raise ValueError("Repeated original source identities")

    return True


# Save only when the logical output has changed.
def save_jobs(jobs):
    OUTPUT_FILE.parent.mkdir(parents=True, exist_ok=True)

    temp_file = OUTPUT_FILE.with_suffix(".json.tmp")

    try:
        with temp_file.open("w", encoding="utf-8") as f:
            json.dump(
                jobs,
                f,
                indent=2,
                ensure_ascii=False,
                sort_keys=True
            )
            f.write("\n")

        if OUTPUT_FILE.exists():
            with OUTPUT_FILE.open("r", encoding="utf-8") as previous:
                with temp_file.open("r", encoding="utf-8") as current:
                    while True:
                        old_chunk = previous.read(65536)
                        new_chunk = current.read(65536)

                        if old_chunk != new_chunk:
                            break

                        if not new_chunk:
                            return False

        os.replace(temp_file, OUTPUT_FILE)
        return True

    finally:
        if temp_file.exists():
            temp_file.unlink()

def check_duplicates():
    incoming = load_jobs()
    combined = combine_jobs(incoming)

    unique, confirmed = deduplicate(combined)
    validate_results(combined, unique)

    merged_count = len(combined) - len(unique)

    # Never overwrite the previous output until validation passes.
    saved = save_jobs(unique)

    def metric(name, value):
        if isinstance(value, int):
            value = f"{value:,}"

        print(f"{name:<38} {value}")

    print("\nDEDUPLICATION RESULTS")
    print("=" * 60)

    metric("Total input records:", len(incoming))
    metric("Duplicate groups:", len(confirmed))
    metric("Duplicate records merged:", merged_count)
    metric("Final unique jobs:", len(unique))

    print("\nFINAL SUMMARY")
    print("=" * 60)

    metric("Identity validation:", "PASSED")
    metric("Output updated:", "YES" if saved else "NO")
    metric("Ready for availability:", "YES")

    print("=" * 60)

    # Keep the original function's return structure.
    return unique, []


if __name__ == "__main__":
    check_duplicates()
