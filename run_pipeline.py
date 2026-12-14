import sys
import subprocess
from pathlib import Path
from datetime import datetime


ROOT = Path(__file__).resolve().parent

# Pipeline execution order
PIPELINE = [
    ("Greenhouse Extraction", "Data_Extraction/greenhouse.py"),
    ("Lever Extraction", "Data_Extraction/lever.py"),
    ("Ashby Extraction", "Data_Extraction/ashby.py"),
    ("Headcount Extraction", "Data_Extraction/headcount.py"),
    ("Deduplication", "Data_Inspection/deduplication.py"),
    ("Job Availability", "Data_Inspection/check_availability.py"),
    ("Transformation and PostgreSQL Loading", "Data_loading/load_jobs.py"),
]


def run_pipeline():
    print("\n" + "=" * 55)
    print("INTERNATIONAL STUDENT JOB DATA PIPELINE")
    print("Started:", datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    print("=" * 55, flush=True)

    failed_extractions = []

    for step, (name, script) in enumerate(PIPELINE, 1):

        # Stop downstream processing if extraction is incomplete
        if step > 4 and failed_extractions:
            print("\nEXTRACTION INCOMPLETE")
            print("Failed sources:", ", ".join(failed_extractions))
            print("Pipeline stopped. Database loading will not continue.")
            return False

        file_path = ROOT / script

        print(f"\n[{step}/{len(PIPELINE)}] {name}")
        print("-" * 55, flush=True)

        try:
            if not file_path.is_file():
                raise FileNotFoundError(f"File not found: {script}")

            subprocess.run(
                [sys.executable, str(file_path)],
                cwd=ROOT,
                check=True,
            )

            print(f"COMPLETED: {name}", flush=True)

        except subprocess.CalledProcessError as error:
            print(f"\nFAILED: {name}", flush=True)
            print(f"Exit code: {error.returncode}", flush=True)

            if step <= 4:
                failed_extractions.append(name)
                print("Continuing remaining extraction sources.", flush=True)
                continue

            print("Pipeline stopped. Database loading will not continue.")
            return False

        except Exception as error:
            print(f"\nFAILED: {name}", flush=True)
            print(f"Error: {error}", flush=True)

            if step <= 4:
                failed_extractions.append(name)
                print("Continuing remaining extraction sources.", flush=True)
                continue

            return False

    # Check failures when running extraction stages only
    if failed_extractions:
        print("\nEXTRACTION INCOMPLETE")
        print("Failed sources:", ", ".join(failed_extractions))
        return False

    print("\n" + "=" * 55)
    print("PIPELINE COMPLETED SUCCESSFULLY")
    print("Finished:", datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    print("=" * 55, flush=True)

    return True


if __name__ == "__main__":
    success = run_pipeline()
    sys.exit(0 if success else 1)