
import io
import json
import logging
import os
import re
import sys

from collections import Counter, defaultdict
from contextlib import redirect_stdout
from datetime import datetime, timezone
from difflib import SequenceMatcher
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import psycopg2
from dotenv import load_dotenv


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "Data_Transformation"))

import transform_jobs as transformer

load_dotenv(ROOT / ".env")

JOBS_FILE = ROOT / "data/processed/deduplicated_jobs.json"
LOG_DIR = ROOT / "logs"
LOG_DIR.mkdir(exist_ok=True)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler(
            LOG_DIR / "data_loading.log",
            encoding="utf-8",
        ),
    ],
)

logger = logging.getLogger(__name__)

JOB_FIELDS = [
    "company_id", "job_title", "job_title_short",
    "job_description", "job_url", "job_posted_date",
    "job_locations", "work_from_home", "employment_type",
    "salary_year_avg", "salary_hour_avg", "job_status",
    "last_checked_at", "job_first_seen_at", "job_updated_at",
]

AUTH_FIELDS = [
    "opt_status", "cpt_status", "stem_opt_status",
    "h1b_sponsorship", "visa_sponsorship", "employer_everify",
]

EXPECTED_STAGING = {
    "company_dim": [
        "company_key", "company_name", "company_url",
    ],
    "job_postings_fact": [
        "job_record_key", "company_key",
    ] + JOB_FIELDS[1:],
    "skills_dim": [
        "skill_key", "skill_name", "skill_type",
    ],
    "skills_job_dim": [
        "job_record_key", "skill_key",
    ],
    "job_authorization": [
        "job_record_key",
    ] + AUTH_FIELDS,
    "job_source_postings": [
        "job_record_key", "source", "source_board",
        "source_job_id", "posting_url",
    ],
}

EXPECTED_DB = {
    "company_dim": [
        "company_id", "company_key",
        "company_name", "company_url",
    ],
    "skills_dim": [
        "skill_id", "skill_key",
        "skill_name", "skill_type",
    ],
    "job_postings_fact": [
        "job_id",
    ] + JOB_FIELDS,
    "skills_job_dim": [
        "job_id", "skill_id",
    ],
    "job_authorization": [
        "job_id",
    ] + AUTH_FIELDS,
    "job_source_postings": [
        "posting_id", "job_id", "source",
        "source_board", "source_job_id", "posting_url",
    ],
    "job_identity_map": [
        "job_id", "identity_type", "identity_value",
    ],
    "load_history": [
        "load_id", "started_at", "finished_at",
        "status", "total_jobs", "table_counts",
        "error_message",
    ],
}


REPORT_TABLES = (
    "company_dim",
    "job_postings_fact",
    "job_authorization",
    "job_source_postings",
    "skills_dim",
    "skills_job_dim",
    "job_identity_map",
)


def get_table_counts(cursor):
    counts = {}

    for table in REPORT_TABLES:
        cursor.execute(f"SELECT COUNT(*) FROM {table}")
        counts[table] = cursor.fetchone()[0]

    return counts



def connection_open():
    return psycopg2.connect(
        host=os.getenv("DB_HOST", "localhost"),
        port=os.getenv("DB_PORT", "5432"),
        dbname=os.getenv(
            "DB_NAME", "international_student_jobs"
        ),
        user=os.getenv("DB_USER", "postgres"),
        password=os.getenv("DB_PASSWORD"),
        connect_timeout=10,
    )


def normalize(value):
    return str(value or "").strip().casefold()


def normalize_url(url):
    if not url:
        return None

    parts = urlsplit(str(url).strip())

    if (
        parts.scheme.lower() not in ("http", "https")
        or not parts.hostname
    ):
        return None

    host = parts.hostname.lower()

    if parts.port:
        host += f":{parts.port}"

    tracking = {
        "utm_source", "utm_medium", "utm_campaign",
        "utm_content", "utm_term", "fbclid", "gclid",
    }

    query = sorted(
        (key, value)
        for key, value in parse_qsl(
            parts.query,
            keep_blank_values=True,
        )
        if key.lower() not in tracking
    )

    return urlunsplit((
        "https",
        host,
        parts.path.rstrip("/") or "/",
        urlencode(query),
        "",
    ))


def identity_keys(source):
    keys = []

    src = normalize(source.get("source"))
    board = normalize(source.get("source_board"))
    source_id = str(
        source.get("source_job_id") or ""
    ).strip()

    if src and board and source_id:
        keys.append((
            "ats",
            f"{src}:{board}:{source_id}",
        ))

    url = normalize_url(source.get("posting_url"))

    if url:
        keys.append(("url", url))

    return keys


def as_time(value):
    if not value:
        return None

    if isinstance(value, datetime):
        result = value
    else:
        result = datetime.fromisoformat(
            str(value).replace("Z", "+00:00")
        )

    if result.tzinfo is None:
        result = result.replace(tzinfo=timezone.utc)

    return result


def check_schema(cursor):
    for table, expected in EXPECTED_DB.items():
        cursor.execute("""
            SELECT column_name
            FROM information_schema.columns
            WHERE table_schema = current_schema()
              AND table_name = %s
        """, (table,))

        found = {
            row[0]
            for row in cursor.fetchall()
        }

        missing = set(expected) - found

        if missing:
            raise ValueError(
                f"Database table {table} missing columns: "
                f"{sorted(missing)}"
            )

    for table, expected in EXPECTED_STAGING.items():
        columns = transformer.STAGING_COLUMNS.get(table)

        if columns is None or set(columns) != set(expected):
            raise ValueError(
                f"Transformation schema changed for "
                f"{table}: {columns}"
            )

    logger.info(
        "Database and transformation schemas verified"
    )


def validate_staging(tables):
    for table, expected in EXPECTED_STAGING.items():
        if table not in tables:
            raise ValueError(
                f"Missing staging table: {table}"
            )

        for index, row in enumerate(tables[table]):
            if set(row) != set(expected):
                raise ValueError(
                    f"Invalid staging columns in "
                    f"{table}, row {index}"
                )

    logger.info("Staging columns verified")


def add_identity(cursor, identities, key, job_id):
    current = identities.get(key)

    if current is not None:
        if current != job_id:
            raise ValueError(
                f"Identity {key} belongs to "
                f"jobs {current} and {job_id}"
            )
        return

    cursor.execute("""
        INSERT INTO job_identity_map (
            job_id, identity_type, identity_value
        )
        VALUES (%s, %s, %s)
    """, (
        job_id,
        key[0],
        key[1],
    ))

    identities[key] = job_id


def load_existing_identities(cursor):
    cursor.execute("""
        SELECT identity_type, identity_value, job_id
        FROM job_identity_map
    """)

    identities = {
        (kind, value): job_id
        for kind, value, job_id in cursor.fetchall()
    }

    cursor.execute("""
        SELECT
            job_id, source, source_board,
            source_job_id, posting_url
        FROM job_source_postings
    """)

    for job_id, source, board, source_id, url in cursor.fetchall():
        posting = {
            "source": source,
            "source_board": board,
            "source_job_id": source_id,
            "posting_url": url,
        }

        for key in identity_keys(posting):
            add_identity(
                cursor,
                identities,
                key,
                job_id,
            )

    logger.info(
        "Known job identities: %s",
        len(identities),
    )

    return identities


def load_companies(cursor, records):
    cursor.execute("""
        SELECT company_id, company_key
        FROM company_dim
    """)

    existing = {
        normalize(key): company_id
        for company_id, key in cursor.fetchall()
    }

    inserted = 0
    company_map = {}

    for row in records:
        key = normalize(row["company_key"])

        if not key:
            raise ValueError("Missing company key")

        if key not in existing:
            cursor.execute("""
                INSERT INTO company_dim (
                    company_key,
                    company_name,
                    company_url
                )
                VALUES (%s, %s, %s)
                RETURNING company_id
            """, (
                key,
                row["company_name"],
                row.get("company_url"),
            ))

            existing[key] = cursor.fetchone()[0]
            inserted += 1

        company_map[key] = existing[key]

    logger.info(
        "Companies inserted: %s",
        inserted,
    )

    return company_map, inserted


def load_skills(cursor, records):
    cursor.execute("""
        SELECT skill_id, skill_key
        FROM skills_dim
    """)

    existing = {
        normalize(key): skill_id
        for skill_id, key in cursor.fetchall()
    }

    inserted = 0
    skill_map = {}

    for row in records:
        key = normalize(row["skill_key"])

        if not key:
            raise ValueError("Missing skill key")

        if key not in existing:
            cursor.execute("""
                INSERT INTO skills_dim (
                    skill_key,
                    skill_name,
                    skill_type
                )
                VALUES (%s, %s, %s)
                RETURNING skill_id
            """, (
                key,
                row["skill_name"],
                row["skill_type"],
            ))

            existing[key] = cursor.fetchone()[0]
            inserted += 1

        skill_map[key] = existing[key]

    logger.info(
        "Skills inserted: %s",
        inserted,
    )

    return skill_map, inserted


def load_jobs(
    cursor,
    jobs,
    sources,
    company_map,
    identities,
):
    sources_by_job = {}

    for source in sources:
        sources_by_job.setdefault(
            source["job_record_key"], []
        ).append(source)

    columns = ", ".join(JOB_FIELDS)
    placeholders = ", ".join(
        ["%s"] * len(JOB_FIELDS)
    )
    assignments = ", ".join(
        f"{field} = %s"
        for field in JOB_FIELDS
    )
    differences = " OR ".join(
        f"{field} IS DISTINCT FROM %s"
        for field in JOB_FIELDS
    )

    job_map = {}
    freshness = {}
    matched_jobs = set()

    counts = {
        "inserted": 0,
        "updated": 0,
        "skipped": 0,
    }

    for job in jobs:
        record_key = job["job_record_key"]

        sources_for_job = sources_by_job.get(
            record_key, []
        )

        if not sources_for_job:
            raise ValueError(
                f"Missing source posting for {record_key}"
            )

        keys = set()

        for source in sources_for_job:
            keys.update(identity_keys(source))

        if job.get("job_url"):
            url_key = normalize_url(job["job_url"])

            if url_key:
                keys.add(("url", url_key))

        if not keys:
            raise ValueError(
                f"No job identity: {record_key}"
            )

        matches = {
            identities[key]
            for key in keys
            if key in identities
        }

        if len(matches) > 1:
            raise ValueError(
                f"Multiple existing jobs match "
                f"{record_key}: {matches}"
            )

        company_id = company_map[
            normalize(job["company_key"])
        ]

        incoming = {
            field: job.get(field)
            for field in JOB_FIELDS
        }

        incoming["company_id"] = company_id

        if not matches:
            cursor.execute(f"""
                INSERT INTO job_postings_fact (
                    {columns}
                )
                VALUES ({placeholders})
                RETURNING job_id
            """, [
                incoming[field]
                for field in JOB_FIELDS
            ])

            job_id = cursor.fetchone()[0]

            counts["inserted"] += 1
            freshness[record_key] = True

        else:
            job_id = next(iter(matches))

            cursor.execute(f"""
                SELECT {columns}
                FROM job_postings_fact
                WHERE job_id = %s
                FOR UPDATE
            """, (job_id,))

            found = cursor.fetchone()

            if found is None:
                raise ValueError(
                    f"Job {job_id} not found"
                )

            previous = dict(
                zip(JOB_FIELDS, found)
            )

            # Preserve historical Mars company identity.
            if previous["company_id"] != company_id:
                cursor.execute("""
                    SELECT company_name
                    FROM company_dim
                    WHERE company_id = %s
                """, (previous["company_id"],))

                old_company = cursor.fetchone()[0]

                cursor.execute("""
                    SELECT company_name
                    FROM company_dim
                    WHERE company_id = %s
                """, (company_id,))

                new_company = cursor.fetchone()[0]

                mars_source = any(
                    urlsplit(
                        normalize_url(
                            source.get("posting_url")
                        ) or ""
                    ).hostname in {
                        "careers.mars.com",
                        "mars.wd3.myworkdayjobs.com",
                    }
                    for source in sources_for_job
                )

                old_mars = bool(
                    re.match(
                        r"^mars(?:\b|[ ._-])",
                        normalize(old_company),
                    )
                )

                new_mars = bool(
                    re.match(
                        r"^mars(?:\b|[ ._-])",
                        normalize(new_company),
                    )
                )

                if mars_source and old_mars and new_mars:
                    incoming["company_id"] = previous["company_id"]
                else:
                    raise ValueError(
                        f"Company conflict for job {job_id}: "
                        f"{old_company} -> {new_company}"
                    )

            old_updated = as_time(
                previous["job_updated_at"]
            )

            new_updated = as_time(
                incoming["job_updated_at"]
            )

            incoming_current = (
                old_updated is None
                or (
                    new_updated is not None
                    and new_updated >= old_updated
                )
            )

            candidate = dict(previous)

            if incoming_current:
                for field in JOB_FIELDS:
                    if field not in {
                        "company_id",
                        "job_status",
                        "last_checked_at",
                        "job_first_seen_at",
                    }:
                        if incoming[field] is not None:
                            candidate[field] = incoming[field]

            # Update availability only after a newer check.
            old_checked = as_time(
                previous["last_checked_at"]
            )

            new_checked = as_time(
                incoming["last_checked_at"]
            )

            if (
                new_checked is not None
                and (
                    old_checked is None
                    or new_checked > old_checked
                )
            ):
                if incoming["job_status"] not in (
                    None, "unknown"
                ):
                    candidate["job_status"] = incoming["job_status"]
                    candidate["last_checked_at"] = new_checked

            # Preserve earliest first-seen date.
            old_first = as_time(
                previous["job_first_seen_at"]
            )

            new_first = as_time(
                incoming["job_first_seen_at"]
            )

            if (
                new_first is not None
                and (
                    old_first is None
                    or new_first < old_first
                )
            ):
                candidate["job_first_seen_at"] = new_first

            values = [
                candidate[field]
                for field in JOB_FIELDS
            ]

            cursor.execute(f"""
                UPDATE job_postings_fact
                SET {assignments}
                WHERE job_id = %s
                  AND ({differences})
            """, values + [job_id] + values)

            if cursor.rowcount:
                counts["updated"] += 1
            else:
                counts["skipped"] += 1

            freshness[record_key] = incoming_current

        if job_id in matched_jobs:
            raise ValueError(
                f"Two incoming jobs match database job {job_id}"
            )

        matched_jobs.add(job_id)
        job_map[record_key] = job_id

        for key in keys:
            add_identity(
                cursor,
                identities,
                key,
                job_id,
            )

    logger.info(
        "Jobs inserted=%s updated=%s skipped=%s",
        counts["inserted"],
        counts["updated"],
        counts["skipped"],
    )

    return job_map, freshness, counts


# Preserve confirmed authorization when incoming data is unknown.

def load_authorization(
    cursor,
    records,
    job_map,
    freshness,
):
    counts = Counter()

    for row in records:
        record_key = row["job_record_key"]
        job_id = job_map[record_key]

        values = {
            field: row.get(field)
            for field in AUTH_FIELDS
        }

        columns = ", ".join(AUTH_FIELDS)

        cursor.execute(
            f"SELECT {columns} "
            "FROM job_authorization "
            "WHERE job_id = %s FOR UPDATE",
            (job_id,),
        )

        existing = cursor.fetchone()

        if existing is None:
            placeholders = ", ".join(
                ["%s"] * (len(AUTH_FIELDS) + 1)
            )

            cursor.execute(
                f"INSERT INTO job_authorization "
                f"(job_id, {columns}) "
                f"VALUES ({placeholders})",
                [job_id] + [
                    values[field]
                    for field in AUTH_FIELDS
                ],
            )

            counts["inserted"] += 1
            continue

        if not freshness.get(record_key, False):
            counts["skipped"] += 1
            continue

        previous = dict(zip(AUTH_FIELDS, existing))

        changes = {}

        for field, value in values.items():
            if value is None or value == "unknown":
                continue

            if (
                value == "review"
                and previous[field] not in (
                    None,
                    "unknown",
                    "review",
                )
            ):
                continue

            if value != previous[field]:
                changes[field] = value

        if not changes:
            counts["skipped"] += 1
            continue

        assignments = ", ".join(
            f"{field} = %s"
            for field in changes
        )

        cursor.execute(
            f"UPDATE job_authorization "
            f"SET {assignments} "
            f"WHERE job_id = %s",
            list(changes.values()) + [job_id],
        )

        counts["updated"] += cursor.rowcount

    logger.info("Authorization: %s", dict(counts))

    return dict(counts)



def load_job_skills(
    cursor,
    records,
    job_map,
    skill_map,
    freshness,
):
    skills_by_job = defaultdict(set)

    for row in records:
        record_key = row["job_record_key"]
        skill_key = normalize(row["skill_key"])

        skills_by_job[record_key].add(
            skill_map[skill_key]
        )

    inserted = 0

    for record_key, job_id in job_map.items():
        if not freshness.get(record_key, False):
            continue

        for skill_id in skills_by_job[record_key]:
            cursor.execute("""
                INSERT INTO skills_job_dim (
                    job_id,
                    skill_id
                )
                VALUES (%s, %s)
                ON CONFLICT DO NOTHING
            """, (
                job_id,
                skill_id,
            ))

            inserted += cursor.rowcount

    logger.info(
        "Job skill relationships inserted: %s",
        inserted,
    )

    return inserted


def load_sources(
    cursor,
    records,
    job_map,
    identities,
    freshness=None,
):
    counts = Counter()

    for row in records:
        record_key = row["job_record_key"]
        job_id = job_map[record_key]

        source = str(row["source"]).strip()
        board = str(row["source_board"]).strip()
        source_id = str(row["source_job_id"]).strip()
        url = row["posting_url"]

        if not all((
            source,
            board,
            source_id,
            normalize_url(url),
        )):
            raise ValueError(
                f"Invalid source posting: {record_key}"
            )

        cursor.execute("""
            SELECT
                posting_id,
                job_id,
                posting_url
            FROM job_source_postings
            WHERE source = %s
              AND source_board = %s
              AND source_job_id = %s
            FOR UPDATE
        """, (
            source,
            board,
            source_id,
        ))

        previous = cursor.fetchone()

        if previous:
            posting_id, old_job_id, old_url = previous

            if old_job_id != job_id:
                raise ValueError(
                    "Source identity belongs to another job"
                )

            current = (
                freshness is None
                or freshness.get(record_key, False)
            )

            if (
                current
                and normalize_url(old_url) != normalize_url(url)
            ):
                cursor.execute("""
                    UPDATE job_source_postings
                    SET posting_url = %s
                    WHERE posting_id = %s
                """, (
                    url,
                    posting_id,
                ))

                counts["updated"] += 1

            else:
                counts["skipped"] += 1

        else:
            cursor.execute("""
                INSERT INTO job_source_postings (
                    job_id,
                    source,
                    source_board,
                    source_job_id,
                    posting_url
                )
                VALUES (%s, %s, %s, %s, %s)
            """, (
                job_id,
                source,
                board,
                source_id,
                url,
            ))

            counts["inserted"] += 1

        for identity in identity_keys(row):
            add_identity(
                cursor,
                identities,
                identity,
                job_id,
            )

    logger.info("Source postings: %s", dict(counts))

    return dict(counts)


def verify_database(cursor):
    checks = {
        "Jobs without company": """
            SELECT COUNT(*)
            FROM job_postings_fact j
            LEFT JOIN company_dim c
                ON c.company_id = j.company_id
            WHERE c.company_id IS NULL
        """,
        "Jobs without authorization": """
            SELECT COUNT(*)
            FROM job_postings_fact j
            LEFT JOIN job_authorization a
                ON a.job_id = j.job_id
            WHERE a.job_id IS NULL
        """,
        "Jobs without source postings": """
            SELECT COUNT(*)
            FROM job_postings_fact j
            LEFT JOIN job_source_postings s
                ON s.job_id = j.job_id
            WHERE s.job_id IS NULL
        """,
    }

    for message, sql in checks.items():
        cursor.execute(sql)

        if cursor.fetchone()[0]:
            raise ValueError(message)

    cursor.execute("""
        SELECT COUNT(*)
        FROM job_postings_fact
    """)

    total = cursor.fetchone()[0]

    logger.info(
        "Database validation passed: %s jobs",
        total,
    )

    return total


def reconcile_staging(cursor, tables, identities):
    jobs = {
        row["job_record_key"]: row
        for row in tables["job_postings_fact"]
    }

    if len(jobs) != len(tables["job_postings_fact"]):
        raise ValueError("Duplicate staging job keys")

    sources = defaultdict(list)

    for row in tables["job_source_postings"]:
        sources[row["job_record_key"]].append(row)

    parent = {key: key for key in jobs}

    def root(key):
        while parent[key] != key:
            parent[key] = parent[parent[key]]
            key = parent[key]

        return key

    def union(first, second):
        first = root(first)
        second = root(second)

        if first != second:
            parent[max(first, second)] = min(
                first,
                second,
            )

    seen_identity = {}
    seen_database_job = {}
    identities_by_job = {}

    for key, job in jobs.items():
        keys = set()

        for posting in sources[key]:
            keys.update(identity_keys(posting))

        job_url = normalize_url(job.get("job_url"))

        if job_url:
            keys.add(("url", job_url))

        identities_by_job[key] = keys

        for identity in keys:
            if identity in seen_identity:
                union(key, seen_identity[identity])
            else:
                seen_identity[identity] = key

            existing_id = identities.get(identity)

            if existing_id is not None:
                if existing_id in seen_database_job:
                    union(
                        key,
                        seen_database_job[existing_id],
                    )
                else:
                    seen_database_job[existing_id] = key

    existing_companies = {}

    if seen_database_job:
        cursor.execute("""
            SELECT
                j.job_id,
                c.company_key
            FROM job_postings_fact j
            JOIN company_dim c
                ON c.company_id = j.company_id
            WHERE j.job_id = ANY(%s)
        """, (
            sorted(seen_database_job),
        ))

        existing_companies = dict(cursor.fetchall())

    def company_family(value):
        value = normalize(value)

        if re.match(r"^mars(?:\b|[ ._-])", value):
            return "mars"

        return value

    groups = defaultdict(list)

    for key in jobs:
        groups[root(key)].append(key)

    chosen = {}
    selected = {}
    reviews = Counter()

    for group in groups.values():
        group.sort()

        historical_ids = {
            identities[identity]
            for key in group
            for identity in identities_by_job[key]
            if identity in identities
        }

        companies = {
            company_family(jobs[key]["company_key"])
            for key in group
        }

        titles = [
            normalize(jobs[key]["job_title"])
            for key in group
        ]

        reason = None

        if len(historical_ids) > 1:
            reason = "conflicting_historical_identities"

        elif len(companies) != 1:
            reason = "conflicting_companies"

        elif any(
            not sources[key] or not identities_by_job[key]
            for key in group
        ):
            reason = "missing_source_identity"

        elif len(group) > 1:
            first_title = titles[0]

            if any(
                SequenceMatcher(
                    None,
                    first_title,
                    title,
                ).ratio() < 0.65
                for title in titles[1:]
            ):
                reason = "conflicting_job_titles"

        if not reason and historical_ids:
            existing_id = next(iter(historical_ids))
            previous_company = existing_companies.get(
                existing_id
            )

            if (
                previous_company is None
                or company_family(previous_company)
                not in companies
            ):
                reason = "historical_company_mismatch"

        if reason:
            reviews[reason] += len(group)
            continue

        def rank(key):
            updated = as_time(
                jobs[key].get("job_updated_at")
            )

            return (
                updated.timestamp()
                if updated
                else float("-inf"),
                bool(jobs[key].get("job_description")),
                key,
            )

        representative = max(group, key=rank)

        selected[representative] = jobs[representative]

        for key in group:
            chosen[key] = representative

    output = {
        "job_postings_fact": list(selected.values())
    }

    unique_sources = {}

    for row in tables["job_source_postings"]:
        original = row["job_record_key"]

        if original not in chosen:
            continue

        new_row = dict(
            row,
            job_record_key=chosen[original],
        )

        identity = (
            normalize(row["source"]),
            normalize(row["source_board"]),
            str(row["source_job_id"]).strip(),
        )

        previous = unique_sources.get(identity)

        if (
            previous is None
            or (normalize_url(row.get("posting_url")) or "")
            > (normalize_url(previous.get("posting_url")) or "")
        ):
            unique_sources[identity] = new_row

    output["job_source_postings"] = list(
        unique_sources.values()
    )

    members = defaultdict(list)

    for key, representative in chosen.items():
        members[representative].append(key)

    auth = {
        row["job_record_key"]: row
        for row in tables["job_authorization"]
    }

    output["job_authorization"] = []

    for representative, group in sorted(members.items()):
        row = {"job_record_key": representative}

        for field in AUTH_FIELDS:
            values = {
                auth[key][field]
                for key in group
                if auth[key][field] not in (None, "unknown")
            }

            if field == "employer_everify":
                row[field] = (
                    next(iter(values))
                    if len(values) == 1
                    else None
                )

            elif len(values) == 1:
                row[field] = next(iter(values))

            elif values:
                row[field] = "review"

            else:
                row[field] = "unknown"

        output["job_authorization"].append(row)

    skill_rows = {}

    for row in tables["skills_job_dim"]:
        original = row["job_record_key"]

        if original not in chosen:
            continue

        representative = chosen[original]

        skill_rows[
            (representative, row["skill_key"])
        ] = dict(
            row,
            job_record_key=representative,
        )

    output["skills_job_dim"] = list(
        skill_rows.values()
    )

    companies_used = {
        row["company_key"]
        for row in output["job_postings_fact"]
    }

    skills_used = {
        row["skill_key"]
        for row in output["skills_job_dim"]
    }

    output["company_dim"] = [
        row
        for row in tables["company_dim"]
        if row["company_key"] in companies_used
    ]

    output["skills_dim"] = [
        row
        for row in tables["skills_dim"]
        if row["skill_key"] in skills_used
    ]

    summary = {
        "incoming": len(jobs),
        "selected": len(selected),
        "merged": len(chosen) - len(selected),
        "review": dict(reviews),
    }

    return output, summary


def load_safe_jobs(
    cursor,
    tables,
    company_map,
    skill_map,
    identities,
):
    sources = defaultdict(list)
    skills = defaultdict(list)

    authorization = {
        row["job_record_key"]: row
        for row in tables["job_authorization"]
    }

    for row in tables["job_source_postings"]:
        sources[row["job_record_key"]].append(row)

    for row in tables["skills_job_dim"]:
        skills[row["job_record_key"]].append(row)

    counts = Counter()
    failures = Counter()

    for job in tables["job_postings_fact"]:
        key = job["job_record_key"]
        source_rows = sources[key]

        touched = set()

        for posting in source_rows:
            touched.update(identity_keys(posting))

        url = normalize_url(job.get("job_url"))

        if url:
            touched.add(("url", url))

        # Save the in-memory identity state before writing.
        identity_snapshot = dict(identities)

        cursor.execute("SAVEPOINT job_record")

        try:
            job_map, freshness, changes = load_jobs(
                cursor,
                [job],
                source_rows,
                company_map,
                identities,
            )

            load_authorization(
                cursor,
                [authorization[key]],
                job_map,
                freshness,
            )

            load_job_skills(
                cursor,
                skills[key],
                job_map,
                skill_map,
                freshness,
            )

            load_sources(
                cursor,
                source_rows,
                job_map,
                identities,
                freshness,
            )

            cursor.execute(
                "RELEASE SAVEPOINT job_record"
            )

            counts.update(changes)

        except (
            ValueError,
            TypeError,
            KeyError,
            psycopg2.DataError,
            psycopg2.IntegrityError,
        ) as error:
            cursor.execute(
                "ROLLBACK TO SAVEPOINT job_record"
            )
            cursor.execute(
                "RELEASE SAVEPOINT job_record"
            )

            # Restore Python state as well as PostgreSQL state.
            identities.clear()
            identities.update(identity_snapshot)

            counts["invalid"] += 1
            failures[type(error).__name__] += 1

            logger.warning(
                "Skipped invalid job %s: %s",
                key,
                str(error)[:180],
            )

    return dict(counts), dict(failures)


def main(dry_run=False):
    connection = None
    load_id = None

    try:
        logger.info("DATABASE LOADING STARTED")

        connection = connection_open()

        with connection.cursor() as cursor:
            check_schema(cursor)

        connection.rollback()

        with connection.cursor() as cursor:
            previous_counts = get_table_counts(cursor)

        connection.rollback()
        

        with JOBS_FILE.open(encoding="utf-8") as file:
            raw_jobs = json.load(file)

        if not isinstance(raw_jobs, list):
            raise ValueError("Expected a JSON list")

        with redirect_stdout(io.StringIO()):
            transformer.test_examples()
            transformer.test_known_statements()

        historical = transformer.load_reference(
            transformer.HISTORY_FILE,
            "job_title",
            "proposed_job_title_short",
            "mapping_status",
        )

        aliases = transformer.load_reference(
            transformer.ALIAS_FILE,
            "alias",
            "occupation",
        )

        title_rows = transformer.transform_job_titles(
            raw_jobs,
            historical,
            aliases,
        )

        transformer.validate_titles(
            raw_jobs,
            title_rows,
        )

        valid_pairs = [
            (job, title)
            for job, title in zip(raw_jobs, title_rows)
            if not title["_not_job_listing"]
        ]

        original_jobs = [
            job for job, _ in valid_pairs
        ]

        valid_titles = [
            title for _, title in valid_pairs
        ]

        transformed = transformer.transform_jobs(
            original_jobs,
            valid_titles,
        )

        transformer.validate_jobs(
            original_jobs,
            transformed,
        )

        tables, review = (
            transformer.prepare_database_tables(
                original_jobs,
                transformed,
            )
        )

        
        # Final USA and international-student selection audit.
        selected_keys = {
            job["job_record_key"]
            for job in tables["job_postings_fact"]
        }

        audit = Counter()
        authorization_counts = {
            field: Counter()
            for field in (
                "opt_status",
                "cpt_status",
                "stem_opt_status",
                "h1b_sponsorship",
                "visa_sponsorship",
            )
        }

        problems = []
        location_review = []

        for original, row in zip(original_jobs, transformed):
            key = row["job_record_key"]

            if key not in selected_keys:
                continue

            audit["selected_checked"] += 1

            locations = row.get("job_locations") or []
            location_status = row.get("location_status")

            audit[f"location_{location_status}"] += 1

            # Validate the cleaned U.S. locations.
            valid_locations = bool(locations)

            for location in locations:
                if not isinstance(location, str):
                    valid_locations = False
                    break

                if location == "United States":
                    continue

                if transformer.state_code(location):
                    continue

                if "," in location:
                    region = location.rsplit(",", 1)[-1].strip()

                    if transformer.state_code(region):
                        continue

                valid_locations = False
                break

            if not valid_locations:
                audit["invalid_us_location"] += 1
                problems.append((
                    key,
                    "invalid_cleaned_location",
                    locations,
                ))

            # Inspect independent canonical source-country evidence.
            countries = set()
            raw_locations = (
                (original.get("job") or {}).get("locations")
                or []
            )

            if isinstance(raw_locations, list):
                for item in raw_locations:
                    if not isinstance(item, dict):
                        continue

                    if item.get("state") != "known":
                        continue

                    value = item.get("value")

                    if not isinstance(value, dict):
                        continue

                    country = str(
                        value.get("country") or ""
                    ).strip().casefold()

                    if country:
                        countries.add(country)

            us_countries = {
                str(country).casefold()
                for country in transformer.US_COUNTRIES
            }

            has_us_country = bool(countries & us_countries)
            has_foreign_country = bool(countries - us_countries)

            if not countries:
                audit["no_explicit_canonical_country"] += 1

                if len(location_review) < 10:
                    location_review.append((
                        key,
                        "country_not_specified",
                        locations,
                    ))

            elif has_us_country and has_foreign_country:
                audit["mixed_canonical_countries"] += 1

                if len(location_review) < 10:
                    location_review.append((
                        key,
                        "mixed_countries",
                        sorted(countries),
                    ))

            elif has_foreign_country:
                audit["foreign_canonical_country"] += 1

                # Check for separate U.S. ATS-location evidence.
                ats_locations = transformer.clean_ats_locations(
                    original
                )

                if not ats_locations:
                    audit["foreign_without_us_ats_evidence"] += 1
                    problems.append((
                        key,
                        "foreign_canonical_no_us_ats",
                        sorted(countries),
                    ))

                elif len(location_review) < 10:
                    location_review.append((
                        key,
                        "foreign_canonical_with_us_ats",
                        {
                            "countries": sorted(countries),
                            "ats_locations": ats_locations,
                        },
                    ))

            # Recheck the final selection decision.
            decision, reason = transformer.classify_opportunity(
                original,
                row,
            )

            audit[f"selection_{decision}"] += 1

            if decision != "keep":
                problems.append((
                    key,
                    "selection_mismatch",
                    reason,
                ))

            eligibility = row.get("eligibility_status")
            audit[f"eligibility_{eligibility}"] += 1

            if eligibility != "keep":
                problems.append((
                    key,
                    "eligibility_mismatch",
                    eligibility,
                ))

            # Read the actual authorization classification fields.
            for field, counts in authorization_counts.items():
                value = row.get(field, "missing")
                counts[str(value)] += 1

            program_fields = (
                "opt_status",
                "cpt_status",
                "stem_opt_status",
            )

            if all(
                row.get(field) == "unknown"
                for field in program_fields
            ):
                audit["all_student_programs_unknown"] += 1

            if any(
                row.get(field) == "accepted"
                for field in program_fields
            ):
                audit["student_program_explicitly_accepted"] += 1

            if any(
                row.get(field) == "not_accepted"
                for field in program_fields
            ):
                audit["student_program_rejection_detected"] += 1

            if row.get("eligibility_reasons"):
                audit["selected_with_restriction_reasons"] += 1

                problems.append((
                    key,
                    "eligibility_reasons_present",
                    row["eligibility_reasons"],
                ))

        print("\n" + "=" * 55)
        print("FINAL USA AND AUTHORIZATION INSPECTION")
        print("=" * 55)

        print("\nUSA LOCATION")
        for name in (
            "selected_checked",
            "location_canonical",
            "location_ats_recovered",
            "no_explicit_canonical_country",
            "mixed_canonical_countries",
            "foreign_canonical_country",
            "foreign_without_us_ats_evidence",
            "invalid_us_location",
        ):
            print(f"{name}: {audit[name]}")

        print("\nINTERNATIONAL STUDENT ELIGIBILITY")
        for name in (
            "eligibility_keep",
            "eligibility_review",
            "eligibility_exclude",
            "selection_keep",
            "selection_review",
            "selection_exclude",
            "all_student_programs_unknown",
            "student_program_explicitly_accepted",
            "student_program_rejection_detected",
            "selected_with_restriction_reasons",
        ):
            print(f"{name}: {audit[name]}")

        print("\nAUTHORIZATION FIELD DISTRIBUTIONS")
        for field, counts in authorization_counts.items():
            print(f"{field}: {dict(sorted(counts.items()))}")

        print("\nLOCATION EXAMPLES NEEDING VERIFICATION")
        for item in location_review[:10]:
            print(item)

        print("\nSELECTION VIOLATIONS")
        print("Total findings:", len(problems))

        for item in problems[:10]:
            print(item)

        critical = (
            audit["invalid_us_location"]
            + audit["foreign_without_us_ats_evidence"]
            + audit["selection_review"]
            + audit["selection_exclude"]
            + audit["eligibility_review"]
            + audit["eligibility_exclude"]
            + audit["selected_with_restriction_reasons"]
        )

        if critical:
            raise ValueError(
                f"Final inspection failed: {critical} critical findings"
            )

        print("\nINSPECTION PASSED - no critical findings")
        print("Source-location uncertainties remain for review.")

        

        if original_jobs and not tables["job_postings_fact"]:
            raise RuntimeError(
                "No eligible jobs reached staging"
            )

        transformer.validate_database_tables(
            tables,
            review,
            allow_identity_review=True,
        )

        validate_staging(tables)

        if not dry_run:
            with connection.cursor() as cursor:
                cursor.execute("""
                    INSERT INTO load_history (
                        started_at,
                        status
                    )
                    VALUES (NOW(), 'running')
                    RETURNING load_id
                """)

                load_id = cursor.fetchone()[0]

            connection.commit()

        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT pg_advisory_xact_lock(472901)"
            )

            identities = load_existing_identities(
                cursor
            )

            reconciled, reconciliation = reconcile_staging(
                cursor,
                tables,
                identities,
            )

            # Validation is strict after identity reconciliation.
            transformer.validate_database_tables(
                reconciled,
                {
                    "jobs_without_source_identity": [],
                    "jobs_with_source_conflicts": [],
                },
            )

            validate_staging(reconciled)

            company_map, companies_added = load_companies(
                cursor,
                reconciled["company_dim"],
            )

            skill_map, skills_added = load_skills(
                cursor,
                reconciled["skills_dim"],
            )

            previous_log_level = logger.level

            try:
                logger.setLevel(logging.WARNING)

                counts, failures = load_safe_jobs(
                    cursor,
                    reconciled,
                    company_map,
                    skill_map,
                    identities,
                )

            finally:
                logger.setLevel(previous_log_level)

            total = verify_database(cursor)

            final_counts = get_table_counts(cursor)

            summary = {
                "total_jobs": total,
                "reconciliation": reconciliation,
                "jobs": counts,
                "record_errors": failures,
                "companies_inserted": companies_added,
                "skills_inserted": skills_added,
                "previous_counts": previous_counts,
                "final_counts": final_counts,
            }

            if not dry_run:
                cursor.execute("""
                    UPDATE load_history
                    SET
                        finished_at = NOW(),
                        status = 'success',
                        total_jobs = %s,
                        table_counts = %s,
                        error_message = NULL
                    WHERE load_id = %s
                """, (
                    total,
                    json.dumps(summary),
                    load_id,
                ))

        if dry_run:
            connection.rollback()

            logger.info(
                "DRY RUN COMPLETE - ALL CHANGES ROLLED BACK"
            )

        else:
            connection.commit()

            logger.info(
                "DATABASE LOADING COMPLETE"
            )

        logger.info("SUMMARY: %s", summary)

        return summary

    except Exception as error:
        logger.exception("DATABASE LOADING FAILED")

        if connection:
            connection.rollback()

            if load_id is not None:
                try:
                    with connection.cursor() as cursor:
                        cursor.execute("""
                            UPDATE load_history
                            SET
                                finished_at = NOW(),
                                status = 'failed',
                                error_message = %s
                            WHERE load_id = %s
                        """, (
                            str(error)[:2000],
                            load_id,
                        ))

                    connection.commit()

                except Exception:
                    connection.rollback()

        raise

    finally:
        if connection:
            connection.close()



def run_database_report(dry_run=False):
    started = datetime.now().astimezone()

    console_handlers = [
        handler
        for handler in logging.getLogger().handlers
        if isinstance(handler, logging.StreamHandler)
        and not isinstance(handler, logging.FileHandler)
    ]

    original_levels = [
        handler.level for handler in console_handlers
    ]

    try:
        for handler in console_handlers:
            handler.setLevel(logging.WARNING)

        with redirect_stdout(io.StringIO()):
            summary = main(dry_run=dry_run)

    finally:
        for handler, level in zip(
            console_handlers,
            original_levels,
        ):
            handler.setLevel(level)

    finished = datetime.now().astimezone()

    print(
        "\nDATABASE LOADING SUMMARY"
        + (" (DRY RUN)" if dry_run else "")
    )
    print("-" * 66)
    print(f"Started : {started:%Y-%m-%d %H:%M:%S}")
    print(f"Finished: {finished:%Y-%m-%d %H:%M:%S}")

    print()
    print(
        f"{'TABLE':<27}"
        f"{'PREVIOUS':>13}"
        f"{'ADDED':>13}"
        f"{'TOTAL':>13}"
    )
    print("-" * 66)

    for table in REPORT_TABLES:
        previous = summary["previous_counts"][table]
        total = summary["final_counts"][table]
        added = total - previous

        print(
            f"{table:<27}"
            f"{previous:>13,}"
            f"{added:>13,}"
            f"{total:>13,}"
        )

    print("-" * 66)

    jobs = summary["jobs"]

    print("\nJOB OPERATIONS")
    print(f"{'New jobs inserted':<35}{jobs.get('inserted', 0):>10,}")
    print(f"{'Existing jobs updated':<35}{jobs.get('updated', 0):>10,}")
    print(f"{'Existing jobs unchanged':<35}{jobs.get('skipped', 0):>10,}")



if __name__ == "__main__":
    run_database_report(
        dry_run="--dry-run" in sys.argv[1:]
    )

