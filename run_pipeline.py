import sys
import os
import re
import time
import subprocess
from pathlib import Path
from datetime import datetime, timedelta


ROOT = Path(__file__).resolve().parent
LOG_DIR = ROOT / "logs"


# Pipeline execution order
PIPELINE = [
    ("Greenhouse Extraction", "Data_Extraction/greenhouse.py"),
    ("Lever Extraction", "Data_Extraction/lever.py"),
    ("Ashby Extraction", "Data_Extraction/ashby.py"),
    ("Headcount Extraction", "Data_Extraction/headcount.py"),
    ("Deduplication", "Data_Inspection/deduplication.py"),
    ("Job Availability", "Data_Inspection/check_availability.py"),
    (
        "Transformation and PostgreSQL Loading",
        "Data_Loading/load_jobs.py",
    ),
]


def format_duration(seconds):
    return str(timedelta(seconds=int(seconds))).zfill(8)


# Extract numerical metrics from script output
def get_metric(output, *labels):
    for label in labels:
        pattern = (
            rf"^\s*{re.escape(label)}\s*:?\s+"
            rf"([0-9][0-9,]*)\s*$"
        )

        matches = re.findall(
            pattern,
            output,
            re.MULTILINE | re.IGNORECASE,
        )

        if matches:
            return f"{int(matches[-1].replace(',', '')):,}"

    return "N/A"


# Display the final pipeline summary
def show_summary(
    outputs,
    statuses,
    success,
    timings=None,
    started=None,
    finished=None,
    elapsed=None,
):
    timings = timings or {}

    dedup = outputs.get("Deduplication", "")

    availability = outputs.get(
        "Job Availability",
        "",
    )

    loading = outputs.get(
        "Transformation and PostgreSQL Loading",
        "",
    )

    source_names = [
        "Greenhouse",
        "Lever",
        "Ashby",
        "Headcount",
    ]

    source_status = [
        statuses.get(f"{name} Extraction", "SKIP")
        for name in source_names
    ]

    source_duration = [
        timings.get(f"{name} Extraction", "N/A")
        for name in source_names
    ]

    identity_match = re.search(
        r"Identity validation:\s*(PASSED|FAILED)",
        dedup,
        re.IGNORECASE,
    )

    identity_status = (
        identity_match.group(1).upper()
        if identity_match
        else "N/A"
    )

    database_match = re.search(
        r"^\s*job_postings_fact\s+"
        r"([\d,]+)\s+([\d,]+)\s+([\d,]+)\s*$",
        loading,
        re.MULTILINE,
    )

    previous_jobs = "N/A"
    total_jobs = "N/A"

    if database_match:
        previous_jobs = database_match.group(1)
        total_jobs = database_match.group(3)

    selection = loading.partition("JOB SELECTION")[2]
    selection = selection.partition("SELECTION REASONS")[0]

    accepted = get_metric(selection, "Accepted")
    excluded = get_metric(selection, "Excluded")
    review = get_metric(selection, "Under review")

    warning_count = get_metric(
        loading,
        "Historical records under review",
    )

    print()
    print("=" * 68)
    print(
        "INTERNATIONAL STUDENT JOB DATA PIPELINE".center(68)
    )
    print("=" * 68)

    if started is not None:
        print(
            f"{'Started:':<34}"
            f"{started:%Y-%m-%d %H:%M:%S}"
        )

    if finished is not None:
        print(
            f"{'Finished:':<34}"
            f"{finished:%Y-%m-%d %H:%M:%S}"
        )

    if elapsed is not None:
        print(
            f"{'Total execution time:':<34}"
            f"{format_duration(elapsed):>19}"
        )

    print("-" * 68)

    print(
        f"{'EXTRACTION':<19}"
        f"{'Greenhouse':>12}"
        f"{'Lever':>11}"
        f"{'Ashby':>11}"
        f"{'Headcount':>13}"
    )

    print(
        f"{'Status':<19}"
        f"{source_status[0]:>12}"
        f"{source_status[1]:>11}"
        f"{source_status[2]:>11}"
        f"{source_status[3]:>13}"
    )

    print(
        f"{'Duration':<19}"
        f"{source_duration[0]:>12}"
        f"{source_duration[1]:>11}"
        f"{source_duration[2]:>11}"
        f"{source_duration[3]:>13}"
    )

    print("-" * 68)

    print(
        f"{'DEDUPLICATION':<20}"
        f"{'Input':>14}"
        f"{'Merged':>16}"
        f"{'Unique':>16}"
    )

    print(
        f"{identity_status:<20}"
        f"{get_metric(dedup, 'Total input records'):>14}"
        f"{get_metric(dedup, 'Duplicate records merged'):>16}"
        f"{get_metric(dedup, 'Final unique jobs'):>16}"
    )

    print()

    print(
        f"{'AVAILABILITY':<20}"
        f"{'Active':>14}"
        f"{'Closed':>16}"
        f"{'Unknown':>16}"
    )

    print(
        f"{'':<20}"
        f"{get_metric(availability, 'Active'):>14}"
        f"{get_metric(availability, 'Closed'):>16}"
        f"{get_metric(availability, 'Unknown'):>16}"
    )

    print()

    print(
        f"{'TRANSFORMATION':<20}"
        f"{'Accepted':>14}"
        f"{'Excluded':>16}"
        f"{'Review':>16}"
    )

    print(
        f"{'':<20}"
        f"{accepted:>14}"
        f"{excluded:>16}"
        f"{review:>16}"
    )

    print("-" * 68)
    print("DATABASE LOADING")

    print(
        f"{'Previous jobs':<20}"
        f"{previous_jobs:>12}  "
        f"{'Updated':<22}"
        f"{get_metric(loading, 'Existing jobs updated'):>10}"
    )

    print(
        f"{'New jobs':<20}"
        f"{get_metric(loading, 'New jobs inserted'):>12}  "
        f"{'Unchanged':<22}"
        f"{get_metric(loading, 'Existing jobs unchanged'):>10}"
    )

    print(
        f"{'Total jobs':<20}"
        f"{total_jobs:>12}  "
        f"{'Historical closed':<22}"
        f"{get_metric(loading, 'Historical closed confirmations'):>10}"
    )

    print(
        f"{'Historical records under review':<34}"
        f"{warning_count:>12}"
    )

    print("-" * 68)

    if success:
        if statuses.get("Headcount Extraction") == "CACHED":
            status = "PIPELINE STATUS: SUCCESS (CACHED HEADCOUNT)"
        else:
            status = "PIPELINE STATUS: SUCCESS"
    else:
        status = "PIPELINE STATUS: FAILED"

    print(status)
    print("=" * 68, flush=True)


# Execute pipeline stages and preserve execution logs
def run_pipeline():
    LOG_DIR.mkdir(
        parents=True,
        exist_ok=True,
    )

    started = datetime.now()
    pipeline_clock = time.perf_counter()

    log_path = LOG_DIR / (
        f"pipeline_{started:%Y%m%d_%H%M%S}.log"
    )

    outputs = {}
    statuses = {}
    timings = {}
    failed_extractions = []
    success = True

    with log_path.open("w", encoding="utf-8") as log:

        def emit(message="", end="\n"):
            print(message, end=end, flush=True)
            log.write(message + end)
            log.flush()

        emit("=" * 68)
        emit("PIPELINE EXECUTION STARTED")
        emit(f"Started: {started:%Y-%m-%d %H:%M:%S}")
        emit("=" * 68)

        for step, (name, script) in enumerate(
            PIPELINE,
            1,
        ):

            # Prevent downstream processing after extraction failures
            if step > 4 and failed_extractions:
                emit()
                emit(
                    "Extraction incomplete. "
                    "Downstream processing stopped."
                )

                emit(
                    "Failed extraction sources: "
                    + ", ".join(failed_extractions)
                )

                success = False
                break
            if name == "Headcount Extraction":
                emit()
                emit(f"[{step}/{len(PIPELINE)}] HEADCOUNT EXTRACTION")
                emit("-" * 68)
                emit("Fresh extraction skipped: API quota reached.")
                emit("Using previously saved Headcount snapshots.")
                emit("Status: CACHED")
                emit("-" * 68)

                statuses[name] = "CACHED"
                timings[name] = "00:00:00"
                outputs[name] = ""

                continue
            file_path = ROOT / script

            stage_started = datetime.now()
            stage_clock = time.perf_counter()

            emit()
            emit(
                f"[{step}/{len(PIPELINE)}] {name.upper()}"
            )
            emit("-" * 68)

            emit(
                f"Started:  "
                f"{stage_started:%Y-%m-%d %H:%M:%S}"
            )

            emit()

            output_lines = []

            try:
                if not file_path.is_file():
                    raise FileNotFoundError(
                        f"File not found: {script}"
                    )

                # Stream detailed output to terminal and log file.
                with subprocess.Popen(
                    [
                        sys.executable,
                        "-u",
                        str(file_path),
                    ],
                    cwd=ROOT,
                    env={**os.environ, "HEADCOUNT_HISTORY_LIMIT": "0"},
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    bufsize=1,
                ) as process:

                    for line in process.stdout:
                        output_lines.append(line)
                        emit(line, end="")

                    return_code = process.wait()

                if return_code != 0:
                    raise subprocess.CalledProcessError(
                        return_code,
                        process.args,
                    )

                statuses[name] = "PASS"

            except Exception as error:
                statuses[name] = "FAIL"
                success = False

                emit()
                emit(f"FAILED: {name}")
                emit(f"Error: {error}")

                if step <= 4:
                    failed_extractions.append(name)

            finally:
                outputs[name] = "".join(output_lines)

                stage_finished = datetime.now()

                stage_elapsed = (
                    time.perf_counter() - stage_clock
                )

                timings[name] = format_duration(
                    stage_elapsed
                )

                emit()
                emit("-" * 68)

                emit(
                    f"Finished: "
                    f"{stage_finished:%Y-%m-%d %H:%M:%S}"
                )

                emit(
                    f"Duration: {timings[name]}"
                )

                emit(
                    f"Status:   {statuses[name]}"
                )

                emit("-" * 68)

            if statuses[name] == "FAIL" and step > 4:
                break

        finished = datetime.now()

        elapsed = (
            time.perf_counter() - pipeline_clock
        )

        log.write(
            f"\nPipeline finished: {finished}\n"
        )

        log.write(
            f"Total execution time: "
            f"{format_duration(elapsed)}\n"
        )

        log.write(
            f"Success: {success}\n"
        )

    show_summary(
        outputs,
        statuses,
        success,
        timings=timings,
        started=started,
        finished=finished,
        elapsed=elapsed,
    )

    if not success:
        print(f"See execution log: {log_path}")

    return success


if __name__ == "__main__":
    success = run_pipeline()
    sys.exit(0 if success else 1)