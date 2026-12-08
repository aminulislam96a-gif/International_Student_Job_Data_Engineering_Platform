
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
    ("Transformation and PostgreSQL Loading", "Data_Loading/load_jobs.py"),
]


def run_pipeline():
    print("\n" + "=" * 55)
    print("INTERNATIONAL STUDENT JOB DATA PIPELINE")
    print("Started:", datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    print("=" * 55, flush=True)

    for step, (name, script) in enumerate(PIPELINE, 1):
        file_path = ROOT / script

        print(f"\n[{step}/{len(PIPELINE)}] {name}")
        print("-" * 55, flush=True)

        if not file_path.is_file():
            print(f"ERROR: File not found: {script}", flush=True)
            return False

        try:
            subprocess.run(
                [sys.executable, str(file_path)],
                cwd=ROOT,
                check=True,
            )

            print(f"COMPLETED: {name}", flush=True)

        except subprocess.CalledProcessError as error:
            print(f"\nFAILED: {name}", flush=True)
            print(f"Exit code: {error.returncode}", flush=True)
            print("Pipeline stopped. Database loading will not continue.", flush=True)
            return False

        except Exception as error:
            print(f"\nFAILED: {name}", flush=True)
            print(f"Error: {error}", flush=True)
            return False

    print("\n" + "=" * 55)
    print("PIPELINE COMPLETED SUCCESSFULLY")
    print("Finished:", datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    print("=" * 55, flush=True)

    return True


if __name__ == "__main__":
    success = run_pipeline()
    sys.exit(0 if success else 1)
