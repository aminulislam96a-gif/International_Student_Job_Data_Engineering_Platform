
import requests
import csv
import json
import re
import sys
from pathlib import Path
from datetime import datetime, timezone
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


project_root = Path(__file__).resolve().parents[1]
config_file = project_root / "config" / "employer_sources.csv"
source_folder = project_root / "data" / "raw" / "ashby"


# Read active Ashby boards
def load_boards():
    with open(config_file, encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)

        required = {"ats_source", "is_active", "board_name"}

        if not reader.fieldnames or not required.issubset(reader.fieldnames):
            raise ValueError("Employer CSV is missing required columns")

        boards = []

        for employer in reader:
            source = (employer.get("ats_source") or "").strip().lower()
            active = (employer.get("is_active") or "").strip().lower()
            board = (employer.get("board_name") or "").strip()

            if source == "ashby" and active == "true":
                if not board:
                    raise ValueError("Active Ashby employer has no board name")

                if not re.fullmatch(r"[A-Za-z0-9_-]+", board):
                    raise ValueError(f"Invalid Ashby board name: {board}")

                boards.append(board)

    boards = list(dict.fromkeys(boards))

    if not boards:
        raise ValueError("No active Ashby employers found")

    return boards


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

    session.mount("https://", HTTPAdapter(max_retries=retries))

    return session


# Validate job IDs and API response
def validate_jobs(data, board):
    if not isinstance(data, dict):
        raise ValueError(f"{board}: Invalid API response")

    jobs = data.get("jobs")

    if not isinstance(jobs, list):
        raise ValueError(f"{board}: Missing jobs list")

    indexed_jobs = {}

    for job in jobs:
        if not isinstance(job, dict):
            raise ValueError(f"{board}: Invalid job record")

        job_id = job.get("id")

        if job_id is None or isinstance(job_id, bool):
            raise ValueError(f"{board}: Missing job ID")

        job_id = str(job_id).strip()

        if not job_id:
            raise ValueError(f"{board}: Empty job ID")

        if job_id in indexed_jobs:
            raise ValueError(f"{board}: Repeated job ID {job_id}")

        indexed_jobs[job_id] = job

    return indexed_jobs


# Get the latest saved snapshot
def has_changes(board, data):
    previous_files = list(
        source_folder.glob(f"*/{board}_*.json")
    )

    if not previous_files:
        return True

    latest_file = max(
        previous_files,
        key=lambda path: path.stat().st_mtime_ns
    )

    with open(latest_file, encoding="utf-8") as f:
        previous_data = json.load(f)

    if isinstance(previous_data, dict) and "source_payload" in previous_data:
        previous_data = previous_data["source_payload"]

    previous_jobs = validate_jobs(previous_data, board)
    current_jobs = validate_jobs(data, board)

    return current_jobs != previous_jobs


# Save complete raw JSON
def save_jobs(board, data):
    now = datetime.now(timezone.utc)
    folder = source_folder / now.strftime("%Y-%m-%d")
    folder.mkdir(parents=True, exist_ok=True)

    timestamp = now.strftime("%H%M%S_%f")
    output_file = folder / f"{board}_{timestamp}.json"
    temp_file = output_file.with_suffix(".tmp")

    try:
        with open(temp_file, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)

        temp_file.replace(output_file)

    finally:
        if temp_file.exists():
            temp_file.unlink()

    print(f"Saved: {output_file}")


# Extract jobs for one employer
def extract_jobs(session, board):
    url = f"https://api.ashbyhq.com/posting-api/job-board/{board}"

    response = session.get(
        url,
        params={"includeCompensation": "true"},
        headers={"Accept": "application/json"},
        timeout=60
    )

    response.raise_for_status()
    data = response.json()

    jobs = validate_jobs(data, board)

    if has_changes(board, data):
        save_jobs(board, data)
        print(f"{board}: {len(jobs)} jobs extracted")
        return len(jobs), True

    print(f"{board}: no job changes - skipped saving")
    return len(jobs), False


def main():
    try:
        boards = load_boards()
    except (OSError, ValueError) as e:
        print(f"Ashby configuration error: {e}")
        return 1

    failed = []
    total_jobs = 0
    changed = 0

    session = create_session()

    try:
        for board in boards:
            try:
                count, saved = extract_jobs(session, board)

                total_jobs += count

                if saved:
                    changed += 1

            except (
                requests.RequestException,
                OSError,
                ValueError,
                TypeError
            ) as e:
                print(f"{board}: extraction failed - {e}")
                failed.append(board)

    finally:
        session.close()

    print("\nASHBY EXTRACTION SUMMARY")
    print("=" * 40)
    print(f"Employers: {len(boards)}")
    print(f"Jobs extracted: {total_jobs}")
    print(f"Changed snapshots: {changed}")
    print(f"Failed employers: {len(failed)}")

    for board in failed:
        print(f"Failed: {board}")

    if failed:
        print("Ashby extraction incomplete")
        return 1

    print("Ashby extraction completed successfully")
    return 0


if __name__ == "__main__":
    sys.exit(main())
