# International Student Job Data Engineering Platform

## Project Summary

This project focuses on building a data engineering pipeline that collects job postings from Greenhouse, Lever, Ashby, and Headcount. The pipeline removes duplicate jobs, checks job availability, filters U.S. jobs, standardizes job information, classifies work authorization information, and stores the processed data in PostgreSQL.

The main goal is to make the job search easier and more effective for international students.

## Technology Stack

- Python
- PostgreSQL
- SQL
- REST APIs
- JSON
- Requests
- Psycopg2
- Python-dotenv
- VS Code
- Git and GitHub

## How to Run the Project

1. Clone the GitHub repository.
2. Install the required Python libraries:

```
pip install -r requirements.txt
```

3. Create a PostgreSQL database named `international_student_jobs`.
4. Configure the database connection in the `.env` file.
5. Set up and verify the database:

```
python database/setup_database.py
```

6. Run the pipeline:

```
python run_pipeline.py
```

Note: The database connection and all eight tables have been successfully verified. Full pipeline testing is still in progress.