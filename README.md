# International Student Job Data Engineering Platform

**Python · PostgreSQL · SQL · REST APIs · ETL**

As an international student, I often had to read an entire job description to find out whether the employer accepted OPT or CPT, offered sponsorship or required U.S. citizenship. I built this pipeline to collect those statements from four job sources and store them alongside the original postings in PostgreSQL.

The pipeline consolidates duplicate listings, checks availability and records what employers explicitly say about work authorization. If the evidence is unclear, the classification stays `unknown`.

## Results at a glance

| Engineering question | Recorded result |
|---|---|
| How much overlap was there between postings? | 38,133 source records became 14,457 unique jobs, a 62.1% reduction. |
| Did the staged jobs pass validation? | 13,119 jobs passed with zero duplicate source identities, missing descriptions or unverified locations. |
| What changed in PostgreSQL? | 4,190 inserts and 8,289 updates brought the database to 17,181 jobs. |
| What happened when the same data was processed again? | A repeat dry run found all 12,488 selected jobs unchanged. |

These December 2026 results come from separate development runs. Extraction totals describe one collection run. Database totals include previously stored jobs.

## Architecture

![Pipeline architecture from source APIs through processing to PostgreSQL](images/architecture.png)

[Pipeline runner](run_pipeline.py) · [Screen designs](images/Screen_Designs.png) · [Dependencies](requirements.txt)

| Component | Tools |
|---|---|
| Extraction | Python, Requests, REST APIs, JSON |
| Transformation | CSV mappings, regular expressions |
| Storage | PostgreSQL, SQL, Psycopg2 |
| Configuration and testing | Python-dotenv, unittest |

## 1. Extract job postings

| Source | Postings returned | Implementation |
|---|---:|---|
| Greenhouse | 1,311 | [greenhouse.py](Data_Extraction/greenhouse.py) |
| Lever | 383 | [lever.py](Data_Extraction/lever.py) |
| Ashby | 696 | [ashby.py](Data_Extraction/ashby.py) |
| Headcount | 41,710 | [headcount.py](Data_Extraction/headcount.py) |
| **Total** | **44,100** | |

Each extractor handles its source's response format and preserves raw data for inspection and reprocessing. If one extractor fails, the runner can still attempt the remaining sources.

## 2. Resolve duplicate postings

The [deduplication script](Data_Inspection/deduplication.py) uses the source, board and posting ID to distinguish jobs whose numeric IDs overlap. Posting URLs and employer-specific identifiers help match the same opening across platforms.

Dictionary lookups reduce repeated comparisons. Streaming JSON output limits memory use when saving large results.

| Deduplication metric | Count |
|---|---:|
| Accepted source records | 38,133 |
| Duplicate groups | 2,913 |
| Records merged | 23,676 |
| Unique jobs | 14,457 |

<details>
<summary>View deduplication results and identity validation</summary>

![Deduplication summary with 14,457 unique jobs and passing identity validation](images/deduplication_results.png)

</details>

## 3. Check availability

The [availability checker](Data_Inspection/check_availability.py) combines evidence from the sources associated with each job. A failed API request alone cannot close a posting.

| Status | Decision | Jobs |
|---|---|---:|
| Active | At least one source confirms availability | 14,162 |
| Closed | All available source evidence confirms closure | 295 |
| Unknown | Evidence is insufficient | 0 |

<details>
<summary>View availability results across 32 ATS boards</summary>

![Availability summary with 32 successful board checks and zero failed checks](images/availability_results.png)

</details>

## 4. Transform and filter jobs

The [transformation script](Data_Transformation/transform_jobs.py) cleans descriptions, normalizes company names and locations, extracts skills and validates required fields. The [title standardizer](Data_Transformation/transform_job_titles.py) uses two CSV reference files to map title variations to a common occupation.

### Work authorization

The [classifier](Data_Transformation/transform_work_authorization.py) checks the full description for OPT, CPT, STEM OPT, H-1B, visa sponsorship, E-Verify, citizenship, permanent residency, clearance and export control statements.

For example, “We accept OPT candidates” and “We do not accept OPT candidates” contain the same keyword. The surrounding words determine how the pipeline classifies each statement.

| Condition | Pipeline action |
|---|---|
| U.S. citizenship is mandatory | Exclude |
| Permanent residency is mandatory | Exclude |
| Security clearance is mandatory | Exclude |
| Job is located exclusively outside the United States | Exclude |
| U.S. location cannot be verified | Send for review |
| Employer explicitly accepts OPT or CPT | Record acceptance for that program |
| Employer offers or declines sponsorship | Record the sponsorship policy separately |
| Authorization information is missing | Preserve `unknown` |

A positive classification still has to pass the other filters. The pipeline records employer statements and cannot guarantee an applicant's eligibility.

<details>
<summary>View authorization classifications and 31 passing statement tests</summary>

![Classifier output with program statuses and restriction signals](images/authorization_results.png)

The screenshot shows the classifier's preliminary decisions. Location and data quality checks also affect final staging counts.

</details>

### Staging results

Of 14,457 unique records, the pipeline removed two non-job listings and quarantined one invalid record. It classified the remaining 14,454 records as follows.

| Outcome | Records |
|---|---:|
| Ready for database reconciliation | 13,119 |
| Excluded | 1,266 |
| Sent for review | 69 |

<details>
<summary>View data quality checks before and after filtering</summary>

![Staging validation passed for 13,119 jobs with zero missing descriptions or unverified locations](images/staging_validation.png)

</details>

## 5. Load PostgreSQL incrementally

The [loader](Data_loading/load_jobs.py) checks incoming identities against stored jobs before inserting or updating records. It preserves source relationships, handles availability changes and separates conflicts for review.

Of 13,119 staged records, the loader merged 141, set aside 490 for review and selected 12,488 for loading.

| Metric | Database load | Repeat dry run |
|---|---:|---:|
| Jobs before processing | 12,991 | 17,181 |
| Selected records | 12,488 | 12,488 |
| Inserts | 4,190 | 0 |
| Updates | 8,289 | 0 |
| Unchanged records | 9 | 12,488 |
| **Jobs after processing** | **17,181** | **17,181** |

The repeat dry run tested idempotency using the same dataset. It found no new or changed jobs and rolled back the transaction.

## Database design

![Entity relationship diagram for the eight PostgreSQL tables](images/ERD_Diagram.png)

| Table | Purpose |
|---|---|
| `company_dim` | Employer information |
| `skills_dim` | Standardized skills |
| `job_postings_fact` | Job details and availability |
| `job_authorization` | Work authorization classifications |
| `skills_job_dim` | Many-to-many job and skill relationships |
| `job_source_postings` | Original source postings |
| `job_identity_map` | Identifiers used to match existing jobs |
| `load_history` | Database loading history |

[Schema and constraints](database/schema.sql) · [Database setup](database/setup_database.py)

## Testing

| Check | Recorded result |
|---|---|
| Functional requirements covered | 9 |
| Functional tests on first attempt | 25 of 27 passed |
| Functional tests after fixes and retesting | 27 of 27 passed |
| Authorization statement tests | 31 passed |
| Repeat loading dry run | Zero inserts and zero updates |

The two fixes addressed extraction failures and permanent residency restrictions with alternative eligibility conditions.

The [published unit tests](tests/test_availability_status.py) cover availability decisions. The broader functional results above include separate development checks.

<details>
<summary>View closure, failed request and reopening tests</summary>

![Three availability tests passing, including preservation of active status after a failed request](images/availability_tests.png)

</details>

## Project structure

```text
config/
    employer_sources.csv
data/reference/                         (required local inputs)
    job_title_mapping.csv
    job_title_mapping_full_review.csv
Data_Extraction/
    greenhouse.py
    lever.py
    ashby.py
    headcount.py
Data_Inspection/
    inspect_greenhouse.py
    inspect_lever.py
    inspect_ashby.py
    inspect_headcount.py
    deduplication.py
    check_availability.py
Data_Transformation/
    transform_jobs.py
    transform_job_titles.py
    transform_work_authorization.py
Data_loading/
    load_jobs.py
database/
    schema.sql
    setup_database.py
tests/
    test_availability_status.py
images/
    architecture.png
    ERD_Diagram.png
    Screen_Designs.png
    deduplication_results.png
    availability_results.png
    authorization_results.png
    staging_validation.png
    availability_tests.png
.env.example
requirements.txt
run_pipeline.py
README.md
```

## Installation and setup

You need Git, Python 3, PostgreSQL, a Headcount API key and the two job title mapping files.

### 1. Clone the repository

```bash
git clone https://github.com/aminulislam96a-gif/International_Student_Job_Data_Engineering_Platform.git
cd International_Student_Job_Data_Engineering_Platform
python -m venv .venv
```

Activate the environment with `.\.venv\Scripts\Activate.ps1` in Windows PowerShell or `source .venv/bin/activate` on macOS and Linux.

```bash
python -m pip install -r requirements.txt
```

### 2. Prepare the CSV files

The repository includes [employer_sources.csv](config/employer_sources.csv) for Greenhouse, Lever and Ashby. Use `is_active` to enable or disable individual boards.

**The two job title mapping files must be supplied separately.** Create `data/reference/` and place both populated CSV files there before running transformation.

| File | Columns used |
|---|---|
| `config/employer_sources.csv` | `ats_source`, `board_name`, `company_name`, `is_active` |
| `data/reference/job_title_mapping.csv` | `alias`, `occupation` |
| `data/reference/job_title_mapping_full_review.csv` | `job_title`, `proposed_job_title_short`, `mapping_status` |

Historical mappings marked `review_needed` are skipped.

### 3. Configure PostgreSQL and Headcount

Create the database in PostgreSQL.

```sql
CREATE DATABASE international_student_jobs;
```

Create a private `.env` file in the project root. Keep credentials out of version control.

```env
DB_HOST=localhost
DB_PORT=5432
DB_NAME=international_student_jobs
DB_USER=postgres
DB_PASSWORD=your_database_password
HEADCOUNT_API_KEY=your_headcount_api_key
```

### 4. Run from the project root

| Operation | Command |
|---|---|
| Initialize the schema once | `python database/setup_database.py` |
| Run the published unit tests | `python -m unittest discover -s tests -v` |
| Run the full pipeline and write to PostgreSQL | `python run_pipeline.py` |
| Test loading existing processed data with rollback | `python Data_loading/load_jobs.py --dry-run` |

Regular runs reuse the existing schema.

## Future improvements

- Schedule daily runs and add failure notifications.
- Expand automated tests for classification and incremental loading.
- Monitor changes in source coverage and data quality over time.

## Developed by

**Aminul Islam**  
Computer Science | Washington University of Virginia

[LinkedIn](https://www.linkedin.com/in/aminul-islam-315928234/) · [GitHub](https://github.com/aminulislam96a-gif)
