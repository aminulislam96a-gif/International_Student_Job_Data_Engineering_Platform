
import os
from pathlib import Path

import psycopg2
from dotenv import load_dotenv


ROOT = Path(__file__).resolve().parents[1]
SCHEMA_FILE = ROOT / "database" / "schema.sql"

load_dotenv(ROOT / ".env")


# Expected columns in each database table
EXPECTED_COLUMNS = {
    "company_dim": {
        "company_id", "company_key",
        "company_name", "company_url"
    },

    "skills_dim": {
        "skill_id", "skill_key",
        "skill_name", "skill_type"
    },

    "job_postings_fact": {
        "job_id", "company_id",
        "job_title", "job_title_short",
        "job_description", "job_url",
        "job_posted_date", "job_locations",
        "work_from_home", "employment_type",
        "salary_year_avg", "salary_hour_avg",
        "job_status", "last_checked_at",
        "job_first_seen_at", "job_updated_at"
    },

    "job_authorization": {
        "job_id", "opt_status", "cpt_status",
        "stem_opt_status", "h1b_sponsorship",
        "visa_sponsorship", "employer_everify"
    },

    "skills_job_dim": {
        "job_id", "skill_id"
    },

    "job_source_postings": {
        "posting_id", "job_id",
        "source", "source_board",
        "source_job_id", "posting_url"
    },

    "job_identity_map": {
        "identity_id", "job_id",
        "identity_type", "identity_value",
        "created_at"
    },

    "load_history": {
        "load_id", "started_at",
        "finished_at", "status",
        "total_jobs", "table_counts",
        "error_message"
    }
}


def setup_database():
    with open(SCHEMA_FILE, encoding="utf-8") as file:
        schema_sql = file.read()

    connection = psycopg2.connect(
        host=os.getenv("DB_HOST", "localhost"),
        port=os.getenv("DB_PORT", "5432"),
        dbname=os.getenv("DB_NAME", "international_student_jobs"),
        user=os.getenv("DB_USER", "postgres"),
        password=os.getenv("DB_PASSWORD"),
    )

    try:
        with connection:
            with connection.cursor() as cursor:
                cursor.execute(schema_sql)

                cursor.execute("""
                    SELECT table_name, column_name
                    FROM information_schema.columns
                    WHERE table_schema = 'public'
                """)

                actual_columns = {}

                for table_name, column_name in cursor.fetchall():
                    actual_columns.setdefault(
                        table_name, set()
                    ).add(column_name)

                for table_name, expected in EXPECTED_COLUMNS.items():
                    actual = actual_columns.get(table_name, set())
                    missing = expected - actual

                    if missing:
                        raise RuntimeError(
                            f"{table_name} is missing columns: "
                            f"{sorted(missing)}"
                        )

                # Confirm the source identity constraint exists.
                cursor.execute("""
                    SELECT 1
                    FROM pg_constraint
                    WHERE conrelid = 'job_source_postings'::regclass
                      AND conname = 'source_identity_unique'
                      AND contype = 'u'
                """)

                if cursor.fetchone() is None:
                    raise RuntimeError(
                        "Missing source identity unique constraint"
                    )

        print("Database setup completed.")
        print(f"Tables verified: {len(EXPECTED_COLUMNS)}")
        print("Required columns verified.")
        print("Source identity constraint verified.")
        print("Existing data preserved.")

    finally:
        connection.close()


if __name__ == "__main__":
    setup_database()
