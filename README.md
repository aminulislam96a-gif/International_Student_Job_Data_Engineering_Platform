# International Student Job Data Engineering Platform

![Python](https://img.shields.io/badge/Python-3776AB?style=flat-square&logo=python&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-4169E1?style=flat-square&logo=postgresql&logoColor=white)
![REST API](https://img.shields.io/badge/REST_API-009688?style=flat-square)
![ETL](https://img.shields.io/badge/ETL-Pipeline-orange?style=flat-square)
![Version](https://img.shields.io/badge/Version-1.0-blue?style=flat-square)

A data engineering pipeline that collects U.S. job postings, removes duplicates, standardizes job information, classifies work authorization requirements, checks availability and stores processed data in PostgreSQL.

## Project Overview

International students need to read through the whole job description just to find out if the job is suitable for them because many jobs published online require security clearance, and some are only open to green card holders or U.S. citizens.

As an international student, I have faced those problems, and when I talked to my friends, they were saying the same thing. The main purpose of this project is to make job searching effective for international students by organizing job information and work authorization evidence in PostgreSQL.

## Project Highlights

| Metric | Recorded Result |
|---|---:|
| Integrated Data Sources | 4 |
| Source Records Processed | 38,694 |
| Duplicate Records Merged | 23,837 |
| Record Reduction | 61.6% |
| Unique Jobs After Deduplication | 14,857 |
| Accepted Jobs After Transformation | 13,517 |
| Total Jobs Stored in PostgreSQL | **18,339** |
| Functional Tests Passed After Retesting | 27/27 |
| Authorization Statement Tests Passed | 31 |

*Final processing results are from December 16, 2026, with cached Headcount data. Functional and idempotency tests were recorded during earlier development runs.*

[Project Scope](#project-scope) · [Project Difference](#how-my-project-is-different) · [Architecture](#system-architecture) · [Implementation](#engineering-implementation) · [Database](#database-design) · [Results](#final-pipeline-execution) · [Testing](#testing-and-data-quality) · [Setup](#installation-and-setup) · [SQL Example](#querying-the-database) · [Limitations](#limitations-and-future-improvements)

## Project Scope

| Intended User | Purpose |
|---|---|
| International Students | Find relevant job and work authorization information through future applications |
| University Career-Service Departments | Use processed data for career-service websites |
| Researchers | Analyze employment and work authorization information |

This project focuses on building a reliable data engineering pipeline rather than building a website or application.

## How My Project Is Different

I researched [ats-jobs](https://github.com/axmaier/ats-jobs), [open-jobs-data](https://github.com/ConorsCode/open-jobs-data) and [ATS Job Aggregator](https://github.com/wickfeed/ats-job-aggregator). These projects helped me understand job collection, standardization, automated updates and availability tracking.

The main difference between my project and the reference projects is that the job description is my top priority since that is where I get work authorization information. I also focus on verified U.S. jobs and preserve original job descriptions for future work.

I use rule-based text classification with Python regular expressions. If we do not find any clear work authorization information, we leave that section as `unknown` instead of guessing that the job is available to international students.

## System Architecture

![System Architecture](images/architecture.png)

<details>
<summary>View pipeline execution order and screen designs</summary>

![Pipeline Execution Order](images/Execution_order.png)
![Screen Designs](images/Screen_Designs.png)

</details>

## Technology Stack

| Layer | Technology | Purpose |
|---|---|---|
| Presentation / Output | Terminal, SQL | Check pipeline and database results |
| Application | Python | Collect, clean, deduplicate and transform jobs |
| Integration | REST APIs, Requests | Collect source information |
| File Storage | JSON, CSV | Store source data and reference mappings |
| Database | PostgreSQL, Psycopg2 | Store structured records |
| Classification | Regular Expressions | Identify work authorization information |
| Configuration | Python-dotenv | Keep credentials separate from code |
| Testing | Unittest | Test system behavior |
| Development | VS Code, Git, GitHub, Draw.io | Development and system design |

## Data Sources

| Source | Earlier Extraction Count | Implementation |
|---|---:|---|
| Greenhouse | 1,311 | [greenhouse.py](Data_Extraction/greenhouse.py) |
| Lever | 383 | [lever.py](Data_Extraction/lever.py) |
| Ashby | 696 | [ashby.py](Data_Extraction/ashby.py) |
| Headcount | 41,710 | [headcount.py](Data_Extraction/headcount.py) |
| **Total** | **44,100** | |

I initially chose three sources and added Headcount to increase job coverage and focus on selected employers. These extraction counts are from an earlier run, not the final processing dataset.

## Engineering Implementation

### 1. Data Extraction

I used Python to collect jobs from all four sources while preserving original job IDs, source information and complete descriptions when available. Each extractor handles its own response structure and saves raw data in JSON. If one source fails, the remaining extraction sources can still be attempted.

[Extraction scripts](Data_Extraction/) · [Employer configuration](config/employer_sources.csv)

### 2. Cross-Source Deduplication

Two jobs can have the same title and location but still be different jobs. I used source names, board names, original job IDs, posting URLs and employer-specific identifiers to identify matching records. Dictionary-based matching reduces repeated comparisons, and streaming JSON output reduces memory usage.

| Metric | Final Result |
|---|---:|
| Source Records | 38,694 |
| Records Merged | 23,837 |
| Unique Jobs | 14,857 |
| Identity Validation | Passed |

<details>
<summary>View earlier deduplication evidence</summary>

![Deduplication Results](images/deduplication_results.png)

</details>

[Deduplication logic](Data_Inspection/deduplication.py)

### 3. Job Availability Tracking

If a source request fails, the existing job status is not automatically changed to closed. If a previously closed job becomes available again and its identity is confirmed, its status can change back to active.

| Status | Meaning | Final Count |
|---|---|---:|
| Active | Available evidence indicates the job is listed | 14,828 |
| Closed | Evidence confirms closure | 29 |
| Unknown | Insufficient information | 0 |

Cached observations retain their original timestamps and do not represent fresh availability checks.

<details>
<summary>View earlier availability results</summary>

![Availability Results](images/availability_results.png)

</details>

[Availability checking](Data_Inspection/check_availability.py)

### 4. Data Transformation

For data transformation, I used the deduplicated job data and availability information as input. I cleaned job titles, company names, descriptions, locations, URLs, dates and salary information. I used two CSV mapping files to standardize job titles and country, city and state information to verify U.S. locations.

| Input Jobs | Transformed | Accepted | Excluded | Review |
|---:|---:|---:|---:|---:|
| 14,857 | 14,854 | 13,517 | 1,273 | 64 |

Two non-job records were removed and one invalid record was separated before selection.

[Transformation](Data_Transformation/transform_jobs.py) · [Title standardization](Data_Transformation/transform_job_titles.py)

### 5. Work Authorization Classification

I clean the description and use positive and negative regex patterns to identify OPT, CPT, STEM OPT, H-1B sponsorship, visa sponsorship and E-Verify information. For example, “we accept OPT candidates” and “we do not accept OPT candidates” contain the same keyword but have different meanings. The classifier also checks citizenship, permanent residency, security clearance and export control restrictions.

| Condition | Pipeline Decision |
|---|---|
| Applicants must be U.S. citizens | Rejected |
| An active security clearance is required | Rejected |
| Only for green card holders | Rejected |
| Job located outside the United States | Excluded |
| U.S. location cannot be verified | Review |
| Explicit OPT or CPT acceptance | Record program-specific acceptance |
| Sponsorship offered or declined | Record sponsorship policy |
| No clear authorization information | Unknown; keep if other criteria are met |

The number of jobs with clear OPT, CPT and STEM OPT information was lower than I initially expected. In the final staged dataset, 13,517 jobs had unknown OPT status and five had explicit CPT acceptance. Classification records employer evidence and does not guarantee eligibility.

<details>
<summary>View earlier authorization classification evidence</summary>

![Authorization Results](images/authorization_results.png)

</details>

[Authorization classifier](Data_Transformation/transform_work_authorization.py)

### 6. Incremental Database Loading

I connected Python with PostgreSQL using psycopg2 and stored credentials separately from the Python code. The loader checks existing identities before inserting new jobs or updating changed records. Unchanged records are skipped, and conflicting identities are separated for review.

Database transactions and per-record savepoints help protect remaining valid records when individual records fail. Regular runs reuse the existing schema.

[Database loader](Data_Loading/load_jobs.py)

## Database Design

![Entity Relationship Diagram](images/ERD_Diagram.png)

We are working with structured data, which is why I chose PostgreSQL to store information in an organized way.

| Table | Purpose |
|---|---|
| `company_dim` | Company information |
| `skills_dim` | Standardized skills |
| `job_postings_fact` | Job details and availability |
| `job_authorization` | Work authorization information |
| `skills_job_dim` | Job and skill relationships |
| `job_source_postings` | Original source relationships |
| `job_identity_map` | Job identity matching |
| `load_history` | Database loading history |

Primary keys, foreign keys, unique constraints and indexes support data integrity.

[Database schema](database/schema.sql) · [Database setup](database/setup_database.py)

## Final Pipeline Execution

![Final Pipeline Execution](images/pipeline_execution.png)

The December 16, 2026 run completed in **36 minutes and 54 seconds**. Greenhouse, Lever and Ashby were extracted directly; saved Headcount snapshots were reused because of an API rate limit. The screenshot is a regenerated summary of the original execution log after correcting a display parsing issue.

| Database Table | Previous | Added | Final |
|---|---:|---:|---:|
| company_dim | 47 | 0 | 47 |
| job_postings_fact | 18,335 | 4 | 18,339 |
| job_authorization | 18,335 | 4 | 18,339 |
| job_source_postings | 28,531 | 4 | 28,535 |
| skills_dim | 178 | 0 | 178 |
| skills_job_dim | 99,466 | 19 | 99,485 |
| job_identity_map | 62,498 | 8 | 62,506 |

The loader inserted 4 new jobs, updated 1,692 existing jobs and identified 11,190 unchanged jobs. Historical reconciliation left 490 records under review. The database total includes records from previous runs, not only currently active jobs.

## Testing and Data Quality

| Validation Check | Recorded Result |
|---|---|
| Functional Tests After Retesting | 27/27 passed |
| Authorization Statement Tests | 31 passed |
| Duplicate Source Identities in Final Staging | 0 |
| Missing Descriptions in Final Staging | 0 |
| Unverified Locations in Final Staging | 0 |
| Final Staging Validation | Passed |

<details>
<summary>View earlier staging validation and availability tests</summary>

![Staging Validation](images/staging_validation.png)
![Availability Tests](images/availability_tests.png)

</details>

An earlier repeat dry run found all 12,488 selected jobs unchanged, with zero inserts and zero updates. The transaction was rolled back and the database count remained 17,181. The published unit tests cover availability; broader functional results include separate development checks.

[Published tests](tests/)

## Project Structure

![Project Structure](images/Project_Structure.png)

| Directory / File | Responsibility |
|---|---|
| `Data_Extraction/` | Source extractors |
| `Data_Inspection/` | Inspection, deduplication and availability |
| `Data_Transformation/` | Standardization and authorization classification |
| `Data_Loading/` | PostgreSQL loading |
| `database/` | Schema and initialization |
| `config/` | Employer configuration CSV |
| `data/reference/` | Two title mapping CSV files |
| `tests/`, `images/` | Unit tests and project documentation |
| `run_pipeline.py` | Pipeline execution |

Raw data, processed data, credentials and execution logs are excluded from version control.

## Installation and Setup

### 1. Clone and install dependencies

```bash
git clone https://github.com/aminulislam96a-gif/International_Student_Job_Data_Engineering_Platform.git
cd International_Student_Job_Data_Engineering_Platform
python -m venv .venv
source .venv/Scripts/activate  # Windows Git Bash
python -m pip install -r requirements.txt
```

For Linux/macOS, activate with `source .venv/bin/activate`; for PowerShell, use `.\.venv\Scripts\Activate.ps1`.

### 2. Configure PostgreSQL and source inputs

Create a PostgreSQL database (for example, `CREATE DATABASE international_student_jobs;`). Copy `.env.example` to `.env` and set `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, `DB_PASSWORD` and `HEADCOUNT_API_KEY`. Keep credentials private.

The reference files are `config/employer_sources.csv`, `data/reference/job_title_mapping.csv` and `data/reference/job_title_mapping_full_review.csv`. Historical mappings marked `review_needed` are skipped.

### 3. Initialize and run

The runner currently skips fresh Headcount extraction. To reproduce the four-source run, a fresh clone requires valid saved Headcount snapshots under `data/raw/headcount/`. When API access is available, run `python Data_Extraction/headcount.py` separately to collect snapshots first.

| Operation | Command |
|---|---|
| Initialize schema once | `python database/setup_database.py` |
| Execute pipeline | `python run_pipeline.py` |
| Run unit tests | `python -m unittest discover -s tests -v` |
| Dry run with processed data | `python Data_Loading/load_jobs.py --dry-run` |

## Querying the Database

Count stored jobs by OPT classification and availability status.

```sql
SELECT j.job_status, a.opt_status, COUNT(*) AS job_count
FROM job_postings_fact AS j
JOIN job_authorization AS a ON a.job_id = j.job_id
GROUP BY j.job_status, a.opt_status
ORDER BY j.job_status, a.opt_status;
```

## Limitations and Future Improvements

Work authorization classification depends on employer statements, cached observations may be stale, API quotas limit collection, and historical identity conflicts still require review. Automated daily execution and a job-search website are outside the current implementation.

Future improvements include daily scheduling, bounded API retries, expanded source coverage, additional tests and data quality monitoring. One important lesson from this project is that collecting job information is not enough; the data must be checked, standardized and validated before it can be useful.

## Developed by

**Aminul Islam**  
Computer Science — Washington University of Virginia  
Capstone Project | December 2026

[LinkedIn](https://www.linkedin.com/in/aminul-islam-315928234/) · [GitHub](https://github.com/aminulislam96a-gif)