
import csv
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


ROOT = Path(__file__).resolve().parents[1]
CONFIG_FILE = ROOT / "config" / "employer_sources.csv"
SOURCE_FOLDER = ROOT / "data" / "raw" / "greenhouse"

TIMEOUT = 30


# Read the active Greenhouse employer boards.
def load_boards():
    if not CONFIG_FILE.is_file():
        raise FileNotFoundError(
            f"Employer configuration missing: {CONFIG_FILE}"
        )

    boards = []
    seen = set()

    with CONFIG_FILE.open(
        "r", encoding="utf-8-sig", newline=""
    ) as file:
        reader = csv.DictReader(file)

        required = {"ats_source", "is_active", "board_name"}

        if not reader.fieldnames or not required.issubset(
            set(reader.fieldnames)
        ):
            raise ValueError(
                "Employer CSV is missing required columns"
            )

        for row_number, employer in enumerate(reader, start=2):
            source = (
                employer.get("ats_source") or ""
            ).strip().lower()

            active = (
                employer.get("is_active") or ""
            ).strip().lower()

            if source != "greenhouse" or active != "true":
                continue

            board = (
                employer.get("board_name") or ""
            ).strip()

            if not board:
                raise ValueError(
                    f"Missing Greenhouse board on CSV row {row_number}"
                )

            # Board names are used in URLs and filenames.
            if not re.fullmatch(r"[A-Za-z0-9_-]+", board):
                raise ValueError(
                    f"Invalid Greenhouse board name: {board}"
                )

            if board.lower() not in seen:
                seen.add(board.lower())
                boards.append(board)

    if not boards:
        raise ValueError(
            "No active Greenhouse boards found in employer_sources.csv"
        )

    return boards


# Retry temporary request failures.
def create_session():
    session = requests.Session()

    retry = Retry(
        total=3,
        connect=3,
        read=3,
        status=3,
        backoff_factor=1,
        status_forcelist=[429, 500, 502, 503, 504],
        allowed_methods=["GET"],
        respect_retry_after_header=True,
    )

    adapter = HTTPAdapter(max_retries=retry)

    session.mount("https://", adapter)

    return session


# Validate the API response before using it.
def validate_response(data, board):
    if not isinstance(data, dict):
        raise ValueError(
            f"{board}: Expected a JSON object"
        )

    jobs = data.get("jobs")

    if not isinstance(jobs, list):
        raise ValueError(
            f"{board}: Missing or invalid jobs list"
        )

    indexed_jobs = {}

    for index, job in enumerate(jobs):
        if not isinstance(job, dict):
            raise ValueError(
                f"{board}: Invalid job at index {index}"
            )

        job_id = job.get("id")

        if job_id is None or isinstance(job_id, bool):
            raise ValueError(
                f"{board}: Missing job ID at index {index}"
            )

        job_id = str(job_id).strip()

        if not job_id:
            raise ValueError(
                f"{board}: Empty job ID at index {index}"
            )

        if job_id in indexed_jobs:
            raise ValueError(
                f"{board}: Duplicate job ID {job_id}"
            )

        indexed_jobs[job_id] = job

    return indexed_jobs


# Find the most recent saved snapshot.
def latest_snapshot(board):
    files = list(
        SOURCE_FOLDER.glob(f"*/{board}_*.json")
    )

    if not files:
        return None

    return max(
        files,
        key=lambda path: (
            path.stat().st_mtime_ns,
            str(path),
        ),
    )


# Read a previous snapshot for comparison.
def read_previous_jobs(path, board):
    with path.open("r", encoding="utf-8") as file:
        data = json.load(file)

    # Support earlier wrapped snapshots.
    if (
        isinstance(data, dict)
        and "source_payload" in data
    ):
        data = data["source_payload"]

    return validate_response(data, board)


# Save complete raw responses without partial files.
def save_snapshot(board, data):
    now = datetime.now(timezone.utc)

    folder = SOURCE_FOLDER / now.strftime("%Y-%m-%d")
    folder.mkdir(parents=True, exist_ok=True)

    timestamp = now.strftime("%H%M%S_%f")
    output_file = folder / f"{board}_{timestamp}.json"

    temporary_file = output_file.with_suffix(".tmp")

    try:
        with temporary_file.open(
            "w", encoding="utf-8"
        ) as file:
            json.dump(
                data,
                file,
                indent=2,
                ensure_ascii=False,
            )

        temporary_file.replace(output_file)

    finally:
        if temporary_file.exists():
            temporary_file.unlink()

    return output_file


# Extract jobs from one employer.
def extract_board(session, board):
    url = (
        "https://boards-api.greenhouse.io/"
        f"v1/boards/{board}/jobs"
    )

    response = session.get(
        url,
        params={"content": "true"},
        timeout=TIMEOUT,
    )

    response.raise_for_status()

    data = response.json()
    current_jobs = validate_response(data, board)

    previous_file = latest_snapshot(board)

    if previous_file:
        previous_jobs = read_previous_jobs(
            previous_file,
            board,
        )

        if current_jobs == previous_jobs:
            print(
                f"{board}: {len(current_jobs)} jobs, "
                "no changes - skipped saving"
            )

            return len(current_jobs), False

    output_file = save_snapshot(board, data)

    print(f"Company board: {board}")
    print(f"Connection successful: HTTP {response.status_code}")
    print(f"Total jobs: {len(current_jobs)}")
    print(f"Saved: {output_file}")

    return len(current_jobs), True


# Run all configured Greenhouse employers.
def main():
    try:
        boards = load_boards()

    except (OSError, ValueError) as error:
        print(f"GREENHOUSE CONFIGURATION ERROR: {error}")
        return 1

    successful = 0
    changed = 0
    total_jobs = 0
    failures = []

    session = create_session()

    try:
        for board in boards:
            try:
                job_count, was_saved = extract_board(
                    session,
                    board,
                )

                successful += 1
                total_jobs += job_count

                if was_saved:
                    changed += 1

            except (
                requests.RequestException,
                OSError,
                ValueError,
                KeyError,
                TypeError,
            ) as error:
                failures.append(board)
                print(
                    f"{board}: extraction failed - {error}"
                )

    finally:
        session.close()

    print("\nGREENHOUSE EXTRACTION SUMMARY")
    print("=" * 45)
    print(f"Configured boards: {len(boards)}")
    print(f"Successful boards: {successful}")
    print(f"New or changed snapshots: {changed}")
    print(f"Jobs returned: {total_jobs}")
    print(f"Failed boards: {len(failures)}")

    for board in failures:
        print(f"Failed: {board}")

    if failures:
        print(
            "\nERROR: Greenhouse extraction was incomplete."
        )
        return 1

    print(
        "\nGreenhouse extraction completed successfully."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
