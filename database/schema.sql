
-- International Student Job Data Engineering Platform
-- PostgreSQL schema

BEGIN;


-- 1. Companies
CREATE TABLE IF NOT EXISTS company_dim (
    company_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    company_key TEXT NOT NULL UNIQUE,
    company_name TEXT NOT NULL,
    company_url TEXT,

    CONSTRAINT company_key_not_blank
        CHECK (LENGTH(TRIM(company_key)) > 0),

    CONSTRAINT company_name_not_blank
        CHECK (LENGTH(TRIM(company_name)) > 0)
);


-- 2. Skills
CREATE TABLE IF NOT EXISTS skills_dim (
    skill_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    skill_key TEXT NOT NULL UNIQUE,
    skill_name TEXT NOT NULL,
    skill_type TEXT NOT NULL,

    CONSTRAINT skill_key_not_blank
        CHECK (LENGTH(TRIM(skill_key)) > 0),

    CONSTRAINT skill_name_not_blank
        CHECK (LENGTH(TRIM(skill_name)) > 0),

    CONSTRAINT skill_type_not_blank
        CHECK (LENGTH(TRIM(skill_type)) > 0)
);


-- 3. Job postings
CREATE TABLE IF NOT EXISTS job_postings_fact (
    job_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,

    company_id BIGINT NOT NULL
        REFERENCES company_dim(company_id),

    job_title TEXT NOT NULL,
    job_title_short TEXT NOT NULL,
    job_description TEXT,
    job_url TEXT,
    job_posted_date DATE,

    job_locations TEXT[],
    work_from_home BOOLEAN,
    employment_type TEXT NOT NULL DEFAULT 'unknown',

    salary_year_avg NUMERIC(12, 2),
    salary_hour_avg NUMERIC(12, 2),

    job_status TEXT NOT NULL DEFAULT 'unknown',
    last_checked_at TIMESTAMPTZ,
    job_first_seen_at TIMESTAMPTZ,
    job_updated_at TIMESTAMPTZ,

    CONSTRAINT job_title_not_blank
        CHECK (LENGTH(TRIM(job_title)) > 0),

    CONSTRAINT job_title_short_not_blank
        CHECK (LENGTH(TRIM(job_title_short)) > 0),

    CONSTRAINT employment_type_valid
        CHECK (
            employment_type IN (
                'full_time',
                'part_time',
                'contract',
                'internship',
                'temporary',
                'unknown'
            )
        ),

    CONSTRAINT job_status_valid
        CHECK (
            job_status IN ('active', 'closed', 'unknown')
        ),

    CONSTRAINT salary_year_positive
        CHECK (
            salary_year_avg IS NULL
            OR salary_year_avg > 0
        ),

    CONSTRAINT salary_hour_positive
        CHECK (
            salary_hour_avg IS NULL
            OR salary_hour_avg > 0
        ),

    CONSTRAINT salary_one_unit
        CHECK (
            salary_year_avg IS NULL
            OR salary_hour_avg IS NULL
        )
);


-- 4. Work authorization
CREATE TABLE IF NOT EXISTS job_authorization (
    job_id BIGINT PRIMARY KEY
        REFERENCES job_postings_fact(job_id)
        ON DELETE CASCADE,

    opt_status TEXT NOT NULL DEFAULT 'unknown',
    cpt_status TEXT NOT NULL DEFAULT 'unknown',
    stem_opt_status TEXT NOT NULL DEFAULT 'unknown',
    h1b_sponsorship TEXT NOT NULL DEFAULT 'unknown',
    visa_sponsorship TEXT NOT NULL DEFAULT 'unknown',
    employer_everify BOOLEAN,

    CONSTRAINT opt_status_valid
        CHECK (
            opt_status IN (
                'accepted',
                'not_accepted',
                'unknown',
                'review'
            )
        ),

    CONSTRAINT cpt_status_valid
        CHECK (
            cpt_status IN (
                'accepted',
                'not_accepted',
                'unknown',
                'review'
            )
        ),

    CONSTRAINT stem_opt_status_valid
        CHECK (
            stem_opt_status IN (
                'accepted',
                'not_accepted',
                'unknown',
                'review'
            )
        ),

    CONSTRAINT h1b_status_valid
        CHECK (
            h1b_sponsorship IN (
                'offered',
                'not_offered',
                'unknown',
                'review'
            )
        ),

    CONSTRAINT visa_status_valid
        CHECK (
            visa_sponsorship IN (
                'offered',
                'not_offered',
                'unknown',
                'review'
            )
        )
);


-- 5. Job-skill relationships
CREATE TABLE IF NOT EXISTS skills_job_dim (
    job_id BIGINT NOT NULL
        REFERENCES job_postings_fact(job_id)
        ON DELETE CASCADE,

    skill_id BIGINT NOT NULL
        REFERENCES skills_dim(skill_id),

    PRIMARY KEY (job_id, skill_id)
);


-- 6. Original source postings
CREATE TABLE IF NOT EXISTS job_source_postings (
    posting_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,

    job_id BIGINT NOT NULL
        REFERENCES job_postings_fact(job_id)
        ON DELETE CASCADE,

    source TEXT NOT NULL,
    source_board TEXT NOT NULL,
    source_job_id TEXT NOT NULL,
    posting_url TEXT NOT NULL,

    CONSTRAINT source_identity_unique
        UNIQUE (source, source_board, source_job_id),

    CONSTRAINT source_name_not_blank
        CHECK (LENGTH(TRIM(source)) > 0),

    CONSTRAINT source_board_not_blank
        CHECK (LENGTH(TRIM(source_board)) > 0),

    CONSTRAINT source_job_id_not_blank
        CHECK (LENGTH(TRIM(source_job_id)) > 0),

    CONSTRAINT posting_url_not_blank
        CHECK (LENGTH(TRIM(posting_url)) > 0)
);


-- 7. Additional identities for incremental loading
CREATE TABLE IF NOT EXISTS job_identity_map (
    identity_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,

    job_id BIGINT NOT NULL
        REFERENCES job_postings_fact(job_id)
        ON DELETE CASCADE,

    identity_type TEXT NOT NULL,
    identity_value TEXT NOT NULL,

    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    CONSTRAINT job_identity_unique
        UNIQUE (identity_type, identity_value),

    CONSTRAINT identity_type_valid
        CHECK (identity_type IN ('ats', 'url')),

    CONSTRAINT identity_value_not_blank
        CHECK (LENGTH(TRIM(identity_value)) > 0)
);


-- 8. Loading history
CREATE TABLE IF NOT EXISTS load_history (
    load_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,

    started_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    finished_at TIMESTAMPTZ,

    status TEXT NOT NULL DEFAULT 'running',
    total_jobs INTEGER NOT NULL DEFAULT 0,

    table_counts JSONB,
    error_message TEXT,

    CONSTRAINT load_status_valid
        CHECK (
            status IN ('running', 'success', 'failed')
        ),

    CONSTRAINT load_count_valid
        CHECK (total_jobs >= 0),

    CONSTRAINT load_time_valid
        CHECK (
            finished_at IS NULL
            OR finished_at >= started_at
        )
);


-- Indexes
CREATE INDEX IF NOT EXISTS idx_job_company
    ON job_postings_fact(company_id);

CREATE INDEX IF NOT EXISTS idx_job_status_date
    ON job_postings_fact(job_status, job_posted_date DESC);

CREATE INDEX IF NOT EXISTS idx_job_locations
    ON job_postings_fact
    USING GIN (job_locations);

CREATE INDEX IF NOT EXISTS idx_job_remote
    ON job_postings_fact(work_from_home)
    WHERE work_from_home = TRUE;

CREATE INDEX IF NOT EXISTS idx_job_skill_by_skill
    ON skills_job_dim(skill_id);

CREATE INDEX IF NOT EXISTS idx_source_by_job
    ON job_source_postings(job_id);

CREATE INDEX IF NOT EXISTS idx_identity_by_job
    ON job_identity_map(job_id);

CREATE INDEX IF NOT EXISTS idx_load_history_started
    ON load_history(started_at DESC);


COMMIT;
