
import requests
import csv
import json
import sys
from pathlib import Path
from datetime import datetime, timezone
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


project_root = Path(__file__).resolve().parents[1]
config_file = project_root / "config" / "employer_sources.csv"
source_folder = project_root / "data" / "raw" / "lever"


# Read active Lever employers
def load_sites():
    with open(config_file, encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)

        required = {"ats_source", "is_active", "board_name"}

        if not reader.fieldnames or not required.issubset(reader.fieldnames):
            raise ValueError("Employer CSV is missing required columns")

        sites = []

        for employer in reader:
            source = (employer.get("ats_source") or "").strip().lower()
            active = (employer.get("is_active") or "").strip().lower()
            board = (employer.get("board_name") or "").strip()

            if source == "lever" and active == "true":
                if not board:
                    raise ValueError("Active Lever employer has no board name")

                if not all(c.isalnum() or c in "-_" for c in board):
                    raise ValueError(f"Invalid Lever board name: {board}")

                sites.append(board)

    sites = list(dict.fromkeys(sites))

    if not sites:
        raise ValueError("No active Lever employers found")

    return sites


# Retry temporary API failures
def create_session():
    session = requests.Session()

    retries = Retry(
        total=3,
        backoff_factor=1,
        status_forcelist=[429, 500, 502, 503, 504],
        allowed_methods=["GET"],
        respect_retry_after_header=True
    )

    session.mount(
        "https://",
        HTTPAdapter(max_retries=retries)
    )

    return session


# Extract all pages for one employer
def extract_jobs(session, site):
    url = f"https://api.lever.co/v0/postings/{site}"
    all_jobs = []
    seen = set()
    skip = 0
    limit = 100

    while True:
        response = session.get(
            url,
            params={
                "mode": "json",
                "skip": skip,
                "limit": limit
            },
            timeout=60
        )

        response.raise_for_status()
        jobs = response.json()

        if not isinstance(jobs, list):
            raise ValueError(f"{site}: Invalid API response")

        if len(jobs) > limit:
            raise ValueError(f"{site}: Invalid page size")

        for job in jobs:
            if not isinstance(job, dict):
                raise ValueError(f"{site}: Invalid job record")

            job_id = str(job.get("id") or "").strip()

            if not job_id:
                raise ValueError(f"{site}: Missing job ID")

            if job_id in seen:
                raise ValueError(f"{site}: Repeated job ID {job_id}")

            seen.add(job_id)

        all_jobs.extend(jobs)

        if len(jobs) < limit:
            break

        skip += len(jobs)

    return all_jobs


# Compare with the latest saved snapshot
def has_changes(site, jobs):
    previous_files = list(
        source_folder.glob(f"*/{site}_*.json")
    )

    if not previous_files:
        return True

    latest_file = max(
        previous_files,
        key=lambda path: path.stat().st_mtime_ns
    )

    with open(latest_file, encoding="utf-8") as f:
        previous_data = json.load(f)

    if isinstance(previous_data, dict):
        previous_data = previous_data.get("source_payload")

    if not isinstance(previous_data, list):
        raise ValueError(f"{site}: Invalid previous snapshot")

    previous_jobs = {}

    for job in previous_data:
        if not isinstance(job, dict) or not job.get("id"):
            raise ValueError(f"{site}: Invalid previous job record")

        job_id = str(job["id"])

        if job_id in previous_jobs:
            raise ValueError(f"{site}: Duplicate ID in previous snapshot")

        previous_jobs[job_id] = job

    current_jobs = {
        str(job["id"]): job
        for job in jobs
    }

    return current_jobs != previous_jobs


# Save complete JSON safely
def save_jobs(site, jobs):
    now = datetime.now(timezone.utc)
    folder = source_folder / now.strftime("%Y-%m-%d")
    folder.mkdir(parents=True, exist_ok=True)

    timestamp = now.strftime("%H%M%S_%f")
    output_file = folder / f"{site}_{timestamp}.json"
    temp_file = output_file.with_suffix(".tmp")

    try:
        with open(temp_file, "w", encoding="utf-8") as f:
            json.dump(jobs, f, indent=2, ensure_ascii=False)

        temp_file.replace(output_file)

    finally:
        if temp_file.exists():
            temp_file.unlink()

    print(f"Saved: {output_file}")


def main():
    try:
        sites = load_sites()
    except (OSError, ValueError) as e:
        print(f"Lever configuration error: {e}")
        return 1

    failed = []
    total_jobs = 0
    changed = 0

    session = create_session()

    try:
        for site in sites:
            try:
                jobs = extract_jobs(session, site)
                total_jobs += len(jobs)

                if has_changes(site, jobs):
                    save_jobs(site, jobs)
                    changed += 1
                    print(f"{site}: {len(jobs)} jobs extracted")
                else:
                    print(f"{site}: no job changes - skipped saving")

            except (
                requests.RequestException,
                OSError,
                ValueError,
                TypeError
            ) as e:
                print(f"{site}: extraction failed - {e}")
                failed.append(site)

    finally:
        session.close()

    print("\nLEVER EXTRACTION SUMMARY")
    print("=" * 40)
    print(f"Employers: {len(sites)}")
    print(f"Jobs extracted: {total_jobs}")
    print(f"Changed snapshots: {changed}")
    print(f"Failed employers: {len(failed)}")

    for site in failed:
        print(f"Failed: {site}")

    if failed:
        print("Lever extraction incomplete")
        return 1

    print("Lever extraction completed successfully")
    return 0


if __name__ == "__main__":
    sys.exit(main())
