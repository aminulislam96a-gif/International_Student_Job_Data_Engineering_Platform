
import json
import os
import re
import sys
from pathlib import Path
from datetime import datetime, timezone

import requests
from dotenv import load_dotenv
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


project_root = Path(__file__).resolve().parents[1]
load_dotenv(project_root / ".env")

source_folder = project_root / "data" / "raw" / "headcount"

api_url = "https://api.headcountlabs.com/v1/jobs"
api_key = os.getenv("HEADCOUNT_API_KEY")

page_size = 250

companies = [
    "Alarm.com",
    "Appian",
    "Capital One",
    "Hilton",
    "Cvent",
    "Freddie Mac",
    "Mars",
    "Booz Allen Hamilton",
    "Leidos",
    "Noblis",
]


# Retry temporary API failures
def create_session():
    session = requests.Session()

    retries = Retry(
        total=3,
        backoff_factor=1,
        status_forcelist=[408, 429, 500, 502, 503, 504],
        allowed_methods=["GET"],
        respect_retry_after_header=True
    )

    session.mount("https://", HTTPAdapter(max_retries=retries))

    session.headers.update({
        "Authorization": f"Bearer {api_key}",
        "Accept": "application/json"
    })

    return session


# Validate job IDs
def validate_jobs(jobs, company):
    if not isinstance(jobs, list):
        raise ValueError(f"{company}: Invalid jobs list")

    for job in jobs:
        if not isinstance(job, dict):
            raise ValueError(f"{company}: Invalid job record")

        job_id = job.get("job_id")

        if (
            job_id is None
            or isinstance(job_id, bool)
            or not str(job_id).strip()
        ):
            raise ValueError(f"{company}: Job ID is missing")


# Extract all pages for one company
def extract_company(session, company):
    pages = []
    seen_jobs = {}
    used_cursors = set()
    cursor = None
    page_number = 0

    while True:
        params = {
            "country": "US",
            "currentness": "current",
            "company": company,
            "limit": page_size
        }

        if cursor:
            params["cursor"] = cursor

        response = session.get(
            api_url,
            params=params,
            timeout=60
        )

        response.raise_for_status()
        data = response.json()

        if not isinstance(data, dict):
            raise ValueError(f"{company}: Invalid API response")

        jobs = data.get("data")
        validate_jobs(jobs, company)

        next_cursor = data.get("next_cursor")
        unique_jobs = []

        for job in jobs:
            job_id = str(job["job_id"]).strip()

            if job_id in seen_jobs:
                if seen_jobs[job_id] != job:
                    raise ValueError(
                        f"{company}: Conflicting data for job {job_id}"
                    )
                continue

            seen_jobs[job_id] = job
            unique_jobs.append(job)

        page = dict(data)
        page["data"] = unique_jobs
        pages.append(page)

        page_number += 1

        print(
            f"{company}: page {page_number}, "
            f"{len(unique_jobs)} jobs"
        )

        if not next_cursor:
            break

        if not isinstance(next_cursor, str):
            raise ValueError(f"{company}: Invalid pagination cursor")

        if (
            next_cursor == cursor
            or next_cursor in used_cursors
            or not jobs
            or not unique_jobs
        ):
            raise ValueError(
                f"{company}: Pagination failed or repeated page"
            )

        used_cursors.add(next_cursor)
        cursor = next_cursor

    result = {
        "source": "headcount",
        "company_query": company,
        "extracted_at": datetime.now(timezone.utc).isoformat(),
        "complete": True,
        "pages": pages
    }

    return result, seen_jobs


# Read job records from a saved snapshot
def snapshot_jobs(data):
    if not isinstance(data, dict):
        raise ValueError("Invalid previous Headcount snapshot")

    pages = data.get("pages")

    if not isinstance(pages, list):
        raise ValueError("Previous snapshot has no pages")

    jobs = {}

    for page in pages:
        if not isinstance(page, dict):
            raise ValueError("Invalid saved page")

        records = page.get("data")
        validate_jobs(records, "Previous snapshot")

        for job in records:
            job_id = str(job["job_id"]).strip()

            if job_id in jobs and jobs[job_id] != job:
                raise ValueError(
                    f"Conflicting saved job ID: {job_id}"
                )

            jobs[job_id] = job

    return jobs


# Compare with the latest saved snapshot
def has_changes(company, current_jobs):
    company_name = re.sub(
        r"[^a-z0-9]+", "_", company.lower()
    ).strip("_")

    previous_files = list(
        source_folder.glob(f"*/{company_name}_*.json")
    )

    if not previous_files:
        return True

    latest_file = max(
        previous_files,
        key=lambda path: path.stat().st_mtime_ns
    )

    with open(latest_file, encoding="utf-8") as f:
        previous_data = json.load(f)

    previous_jobs = snapshot_jobs(previous_data)

    return current_jobs != previous_jobs


# Save complete raw JSON
def save_snapshot(company, data):
    now = datetime.now(timezone.utc)
    folder = source_folder / now.strftime("%Y-%m-%d")
    folder.mkdir(parents=True, exist_ok=True)

    company_name = re.sub(
        r"[^a-z0-9]+", "_", company.lower()
    ).strip("_")

    timestamp = now.strftime("%H%M%S_%f")
    output_file = folder / f"{company_name}_{timestamp}.json"
    temp_file = output_file.with_suffix(".tmp")

    try:
        with open(temp_file, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)

        temp_file.replace(output_file)

    finally:
        if temp_file.exists():
            temp_file.unlink()

    print(f"Saved: {output_file}")


def main():
    if not api_key:
        print("HEADCOUNT_API_KEY is missing from .env")
        return 1

    total_jobs = 0
    changed = 0
    failed = []
    completed = 0

    session = create_session()

    try:
        for company in companies:
            try:
                data, jobs = extract_company(session, company)
                total_jobs += len(jobs)
                completed += 1

                if has_changes(company, jobs):
                    save_snapshot(company, data)
                    changed += 1
                else:
                    print(
                        f"{company}: no job changes - skipped saving"
                    )

                print(f"{company}: {len(jobs)} unique jobs")

            except (
                requests.RequestException,
                OSError,
                ValueError,
                TypeError
            ) as e:
                print(f"{company}: extraction failed - {e}")
                failed.append(company)

    finally:
        session.close()

    print("\nHEADCOUNT EXTRACTION SUMMARY")
    print("=" * 40)
    print(f"Companies: {len(companies)}")
    print(f"Completed: {completed}")
    print(f"Jobs extracted: {total_jobs}")
    print(f"Changed snapshots: {changed}")
    print(f"Failed companies: {len(failed)}")

    for company in failed:
        print(f"Failed: {company}")

    if failed:
        print("Headcount extraction incomplete")
        return 1

    print("Headcount extraction completed successfully")
    return 0


if __name__ == "__main__":
    sys.exit(main())
