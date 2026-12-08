
import json
import os
import re
import requests

from pathlib import Path
from datetime import datetime, timezone
from collections import Counter, defaultdict
from urllib.parse import urlsplit, parse_qsl, urlencode, quote


ROOT = Path(__file__).resolve().parents[1]

JOBS_FILE = ROOT / "data/processed/deduplicated_jobs.json"
AVAILABILITY_FILE = ROOT / "data/processed/job_availability.json"


def get_value(value):
    if isinstance(value, dict) and "state" in value:
        if value["state"] in ("known", "derived"):
            return value.get("value")
        return None

    return value


def clean_time(value):
    value = get_value(value)

    try:
        if isinstance(value, bool) or value is None:
            return None

        if isinstance(value, (int, float)):
            if value > 100000000000:
                value /= 1000

            date = datetime.fromtimestamp(
                value, timezone.utc
            )

        else:
            date = datetime.fromisoformat(
                str(value).replace("Z", "+00:00")
            )

        if date.tzinfo is None:
            return None

        return date.astimezone(
            timezone.utc
        ).isoformat(timespec="microseconds")

    except (ValueError, TypeError, OverflowError, OSError):
        return None


def clean_job_url(value):
    value = get_value(value)

    if not isinstance(value, str):
        return None

    try:
        url = urlsplit(value.strip())

        if url.scheme in ("http", "https") and url.hostname:
            return value.strip()

    except ValueError:
        pass

    return None


def normalize_url(value):
    url = clean_job_url(value)

    if not url:
        return None

    parsed = urlsplit(url)

    query = sorted(
        (key, value)
        for key, value in parse_qsl(
            parsed.query, keep_blank_values=True
        )
        if not key.lower().startswith("utm_")
        and key.lower() not in ("gclid", "fbclid")
    )

    return (
        parsed.netloc.lower()
        + (parsed.path.rstrip("/") or "/")
        + "?"
        + urlencode(query)
    )


# Identify supported original ATS postings.
def ats_identity(value):
    url = clean_job_url(value)

    if not url:
        return None

    parsed = urlsplit(url)
    parts = parsed.path.strip("/").split("/")

    if not parts or not re.fullmatch(
        r"[A-Za-z0-9][A-Za-z0-9_.-]*", parts[0]
    ):
        return None

    host = parsed.hostname.lower()
    board = parts[0].lower()

    if host in (
        "boards.greenhouse.io",
        "job-boards.greenhouse.io",
    ):
        if (
            len(parts) >= 3
            and parts[1] == "jobs"
            and parts[2].isdigit()
        ):
            return "greenhouse", board, parts[2]

        if len(parts) == 1:
            ids = dict(parse_qsl(parsed.query))

            if ids.get("gh_jid", "").isdigit():
                return "greenhouse", board, ids["gh_jid"]

    if len(parts) >= 2 and host in (
        "jobs.lever.co",
        "jobs.ashbyhq.com",
    ):
        if re.fullmatch(
            r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-"
            r"[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
            r"[0-9a-fA-F]{12}",
            parts[1],
        ):
            source = (
                "lever"
                if host == "jobs.lever.co"
                else "ashby"
            )

            return source, board, parts[1].lower()

    return None


def get_ats_info(source, url):
    identity = ats_identity(url)

    if identity and identity[0] == source:
        return identity[1:]

    return None, None


def url_priority(url):
    host = urlsplit(url).hostname or ""

    if ats_identity(url):
        return 0, url

    if host.endswith(".jobs") or "dejobs.org" in host:
        return 2, url

    return 1, url


# Collect availability evidence from every source record.
def posting_evidence(record):
    evidence = {}
    urls = set()

    def add(
        values,
        status="unknown",
        checked=None,
        posting_key=(),
    ):
        valid = [
            url for value in values
            if (url := clean_job_url(value))
        ]

        urls.update(valid)

        identities = {
            identity for url in valid
            if (identity := ats_identity(url))
        }

        if identities:
            for identity in identities:
                key = ("ats",) + identity

                candidates = [
                    url for url in valid
                    if ats_identity(url) == identity
                ]

                evidence[key] = (
                    min(candidates, key=url_priority),
                    "unknown",
                    None,
                )

            return

        if not valid:
            evidence.setdefault(
                ("unknown",),
                (None, "unknown", None),
            )

            return

        key = (
            "url",
            normalize_url(valid[0]),
        ) + posting_key

        item = (
            min(valid, key=url_priority),
            status if checked else "unknown",
            checked,
        )

        old = evidence.get(key)

        if old is None or (
            item[2] or "",
            item[1] == "active",
        ) > (
            old[2] or "",
            old[1] == "active",
        ):
            evidence[key] = item

    records = record.get("source_records") or [record]

    for item in records:
        if not isinstance(item, dict):
            add([])
            continue

        job = item.get("job") or {}

        if not isinstance(job, dict):
            add([])
            continue

        source = item.get("source")

        if source == "headcount":
            postings = get_value(
                job.get("postings")
            ) or []

            if not postings:
                add([
                    job.get("job_url"),
                    job.get("posting_url"),
                    job.get("url"),
                ])

            for posting in postings:
                if not isinstance(posting, dict):
                    add([])
                    continue

                status = {
                    "listed": "active",
                    "no_longer_listed": "closed",
                }.get(
                    get_value(posting.get("posting_status")),
                    "unknown",
                )

                checked = clean_time(
                    posting.get("last_completed_fetch_at")
                )

                posting_key = tuple(
                    str(get_value(posting.get(field)) or "")
                    for field in (
                        "source",
                        "source_posting_id",
                    )
                )

                add(
                    [
                        posting.get("posting_url"),
                        posting.get("application_url"),
                    ],
                    status,
                    checked,
                    posting_key,
                )

        elif source == "greenhouse":
            add([job.get("absolute_url")])

        elif source == "lever":
            add([
                job.get("hostedUrl"),
                job.get("applyUrl"),
            ])

        elif source == "ashby":
            add([
                job.get("jobUrl"),
                job.get("applyUrl"),
            ])

        else:
            add([])

    url = min(urls, key=url_priority) if urls else None

    return evidence, url


def load_availability():
    if not AVAILABILITY_FILE.exists():
        return {}

    with AVAILABILITY_FILE.open(
        encoding="utf-8"
    ) as file:
        data = json.load(file)

    if not isinstance(data, dict):
        raise ValueError("Invalid availability JSON")

    return data


# Protect the previous availability file.
def save_availability(data):
    AVAILABILITY_FILE.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    temp_file = AVAILABILITY_FILE.with_suffix(".tmp")

    try:
        with temp_file.open(
            "w", encoding="utf-8"
        ) as file:
            json.dump(
                data,
                file,
                indent=2,
                ensure_ascii=False,
            )

        os.replace(temp_file, AVAILABILITY_FILE)

    finally:
        if temp_file.exists():
            temp_file.unlink()


# Fetch a complete public ATS board.
def fetch_jobs(source, board):

    def read(url, params=None):
        response = requests.get(
            url,
            params=params,
            timeout=60,
        )

        response.raise_for_status()

        return response.json()

    def ids_from(rows):
        if not isinstance(rows, list):
            raise ValueError("Invalid ATS jobs list")

        ids = set()

        for row in rows:
            if (
                not isinstance(row, dict)
                or not isinstance(
                    row.get("id"), (str, int)
                )
                or isinstance(row["id"], bool)
                or not str(row["id"]).strip()
            ):
                raise ValueError("Invalid ATS job ID")

            ids.add(str(row["id"]).lower())

        return ids

    board = quote(board, safe="")

    for attempt in range(3):
        try:
            if source == "greenhouse":
                data = read(
                    "https://boards-api.greenhouse.io/"
                    f"v1/boards/{board}/jobs"
                )

                if not isinstance(data, dict):
                    raise ValueError(
                        "Invalid Greenhouse response"
                    )

                ids = ids_from(data["jobs"])
                meta = data.get("meta") or {}

                if not isinstance(meta, dict):
                    raise ValueError(
                        "Invalid Greenhouse metadata"
                    )

                total = meta.get("total")

                if isinstance(total, int) and total != len(ids):
                    raise ValueError(
                        "Incomplete Greenhouse response"
                    )

                return ids

            if source == "lever":
                ids = set()

                for skip in range(0, 100000, 100):
                    batch = read(
                        f"https://api.lever.co/v0/postings/{board}",
                        {
                            "mode": "json",
                            "limit": 100,
                            "skip": skip,
                        },
                    )

                    page = ids_from(batch)

                    if len(page) != len(batch) or ids & page:
                        raise ValueError(
                            "Repeated or overlapping Lever page"
                        )

                    ids.update(page)

                    if len(batch) < 100:
                        return ids

                raise ValueError(
                    "Lever pagination limit reached"
                )

            if source == "ashby":
                rows = read(
                    "https://api.ashbyhq.com/"
                    f"posting-api/job-board/{board}"
                )["jobs"]

                if not isinstance(rows, list):
                    raise ValueError(
                        "Invalid Ashby jobs list"
                    )

                ids = set()

                for row in rows:
                    if not isinstance(row, dict):
                        raise ValueError(
                            "Invalid Ashby record"
                        )

                    if row.get("isListed") is False:
                        continue

                    identity = ats_identity(
                        row.get("jobUrl")
                    )

                    if (
                        not identity
                        or identity[:2] != (
                            "ashby", board.lower()
                        )
                    ):
                        raise ValueError(
                            "Invalid Ashby posting URL"
                        )

                    ids.add(identity[2])

                return ids

        except (
            requests.RequestException,
            ValueError,
            KeyError,
            TypeError,
        ) as error:
            print(
                f"{source}/{board}: "
                f"attempt {attempt + 1} failed: {error}"
            )

            if (
                isinstance(error, requests.HTTPError)
                and error.response is not None
                and error.response.status_code
                in (400, 401, 403, 404)
            ):
                break

    return None


# Active if any posting is confirmed active.
# Closed only if all known postings are confirmed closed.
def resolve_status(evidence):
    active = [
        item for item in evidence.values()
        if item[1] == "active" and item[2]
    ]

    if active:
        checked = max(item[2] for item in active)

        url = min(
            (
                item[0] for item in active
                if item[0]
            ),
            key=url_priority,
            default=None,
        )

        return "active", checked, url

    if evidence and all(
        item[1] == "closed" and item[2]
        for item in evidence.values()
    ):
        checked = max(
            item[2] for item in evidence.values()
        )

        return "closed", checked, None

    return "unknown", None, None


# Keep source identities separate when raw IDs collide.
def record_key(record):
    source = str(record["source"]).lower()
    job_id = str(record["job_id"])
    board = ""

    if source != "headcount":
        job = record.get("job") or {}

        for field in (
            "absolute_url",
            "hostedUrl",
            "applyUrl",
            "jobUrl",
        ):
            identity = ats_identity(job.get(field))

            if identity and identity[0] == source:
                board = identity[1]
                break

        if not board:
            for identity in record.get("identities", []):
                if len(identity) == 3 and identity[0] == source:
                    board = identity[1]
                    break

    return json.dumps(
        [source, board, job_id],
        ensure_ascii=False,
        separators=(",", ":"),
    )


def unknown_entry():
    return {
        "job_url": None,
        "job_status": "unknown",
        "last_checked_at": None,
    }


# Restore known posting identities for historical checks.
def previous_evidence(old):
    evidence = {}

    for item in old.get("postings", []):
        key = tuple(item["key"])

        if key and (
            key[0] != "ats" or len(key) == 4
        ):
            evidence[key] = (
                clean_job_url(item.get("url")),
                "unknown",
                None,
            )

    if not evidence:
        url = clean_job_url(old.get("job_url"))
        identity = ats_identity(url)

        if identity:
            evidence[("ats",) + identity] = (
                url,
                "unknown",
                None,
            )

        evidence[("unknown",)] = (
            None,
            "unknown",
            None,
        )

    return evidence


def refresh_availability(raw_jobs):
    cache = load_availability()

    counts = Counter(
        str(record["job_id"])
        for record in raw_jobs
    )

    variants = defaultdict(dict)

    for key, entry in cache.items():
        if not isinstance(entry, dict):
            continue

        saved = entry.get("variants")

        if isinstance(saved, dict):
            variants[key].update(saved)

        elif entry.get("job_url"):
            variants[key]["legacy"] = entry

    work = {}
    current = defaultdict(set)

    for record in raw_jobs:
        key = str(record["job_id"])
        scoped = record_key(record)

        evidence, url = posting_evidence(record)

        old = variants[key].get(scoped, {})
        legacy = variants[key].get("legacy", {})

        identity = ats_identity(url)

        if (
            not old
            and counts[key] == 1
            and identity
            and identity == ats_identity(
                legacy.get("job_url")
            )
        ):
            old = variants[key].pop("legacy")

        if (key, scoped) in work:
            raise ValueError(
                f"Repeated canonical source identity: {scoped}"
            )

        current[key].add(scoped)

        work[(key, scoped)] = (
            evidence,
            url,
            old,
        )

    # Include previously saved jobs missing from current extraction.
    for key, entries in variants.items():
        for scoped, old in entries.items():
            if (
                (key, scoped) not in work
                and isinstance(old, dict)
            ):
                work[(key, scoped)] = (
                    previous_evidence(old),
                    clean_job_url(old.get("job_url")),
                    old,
                )

    boards = sorted({
        identity[1:3]
        for evidence, _, _ in work.values()
        for identity in evidence
        if identity[0] == "ats"
    })

    live = {}

    # Check each ATS board only once.
    for source, board in boards:
        ids = fetch_jobs(source, board)

        live[(source, board)] = (
            ids,
            clean_time(
                datetime.now(timezone.utc).isoformat()
            ),
        )

    historical = 0
    historical_confirmed = 0

    for (key, scoped), (
        evidence, url, old
    ) in work.items():

        for identity, (
            posting_url, status, checked
        ) in list(evidence.items()):

            if identity[0] == "ats":
                ids, timestamp = live[identity[1:3]]

                if ids is not None:
                    evidence[identity] = (
                        posting_url,
                        "active"
                        if identity[3] in ids
                        else "closed",
                        timestamp,
                    )

        status, checked, active_url = resolve_status(
            evidence
        )

        if scoped not in current[key]:
            historical += 1
            historical_confirmed += int(
                status != "unknown"
            )

        old_time = clean_time(
            old.get("last_checked_at")
        )

        old_status = old.get("job_status")

        if old_status == "not_listed":
            old_status = "closed"

        # Failed or older checks must not erase confirmed status.
        if (
            old_time
            and old_status in ("active", "closed")
            and (not checked or checked < old_time)
        ):
            status = old_status
            checked = old_time
            active_url = None

            previous_url = clean_job_url(
                old.get("job_url")
            )

            if (
                old_status == "active"
                and previous_url
                and any(
                    normalize_url(previous_url)
                    == normalize_url(item[0])
                    for item in evidence.values()
                )
            ):
                active_url = previous_url

        variants[key][scoped] = {
            "job_url": active_url or url,
            "job_status": status,
            "last_checked_at": checked,
            "postings": [
                {
                    "key": list(identity),
                    "url": item[0],
                }
                for identity, item
                in sorted(evidence.items())
            ],
        }

    result = {}

    # Preserve compatibility with existing transformation.
    for key, entries in variants.items():
        if counts[key] == 1 and len(current[key]) == 1:
            alias = entries[next(iter(current[key]))]

        elif counts[key] == 0 and len(entries) == 1:
            alias = next(iter(entries.values()))

        else:
            alias = unknown_entry()

        result[key] = {
            **alias,
            "variants": entries,
        }

    save_availability(result)

    summary = Counter(
        variants[str(record["job_id"])][
            record_key(record)
        ]["job_status"]
        for record in raw_jobs
    )

    collisions = sum(
        count for count in counts.values()
        if count > 1
    )

    print("\nJOB AVAILABILITY SUMMARY")
    print("=" * 45)

    print("Total jobs:", len(raw_jobs))

    for status in ("active", "closed", "unknown"):
        print(
            status.capitalize() + ":",
            summary[status],
        )

    print("Raw ID collision records:", collisions)
    print("Historical cache entries:", historical)

    print(
        "Historical entries with confirmed checks:",
        historical_confirmed,
    )

    print(
        "ATS boards successful:",
        sum(
            ids is not None
            for ids, _ in live.values()
        ),
    )

    print(
        "ATS boards failed:",
        sum(
            ids is None
            for ids, _ in live.values()
        ),
    )

    print("Saved to:", AVAILABILITY_FILE)

    if collisions:
        print(
            "WARNING: Raw-ID collisions require "
            "scoped staging keys before loading."
        )

    return result


def add_saved_availability(cleaned_jobs):
    cache = load_availability()

    for job in cleaned_jobs:
        saved = cache.get(
            str(job["job_id"]), {}
        )

        if not isinstance(saved, dict):
            saved = {}

        matches = (
            job.get("job_url")
            and normalize_url(job["job_url"])
            == normalize_url(saved.get("job_url"))
        )

        job["job_status"] = (
            saved.get("job_status", "unknown")
            if matches else "unknown"
        )

        job["last_checked_at"] = (
            saved.get("last_checked_at")
            if matches else None
        )

    return cleaned_jobs


if __name__ == "__main__":
    with JOBS_FILE.open(
        encoding="utf-8"
    ) as file:
        raw_jobs = json.load(file)

    if not isinstance(raw_jobs, list):
        raise ValueError("Expected a JSON list")

    refresh_availability(raw_jobs)
