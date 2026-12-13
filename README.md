# job-alert

## How to Use

### Amazon job search

Amazon A to Z is included in the regular scraper run. It collects every results
page for technical and non-technical Project/Program/Product Management jobs
in San Francisco or Sunnyvale, California, with the site's Less than 1 year
and 1–3 years industry experience filters. Amazon's experience filters can
still return listings whose qualifications ask for more experience.

The shared title filter in `utils.py` also applies to Amazon results before
database insertion and email alerts. To check Amazon collection alone without
writing to the database or sending email:

```bash
python -c "from scrapers.amazon import fetch_jobs; print(fetch_jobs())"
```

### Y Combinator / Work at a Startup

The regular run includes both supplied Operations searches for `Program Manager`
and `Project Manager`, with full-time jobs, search-relevance ordering, and
`usVisaNotRequired=true`. YC defines that visa filter as `none` or `possible`.
No location, experience, or posting-age limit is added to these searches.

Credentials are stored as `ycombinator_credentials` in Supabase Vault. Apply
`migrations/004_ycombinator_vault.sql`; the backend-only
`get_ycombinator_credentials` function requires `SUPABASE_SERVICE_ROLE_KEY`.
The scraper follows YC's identifier/password and SSO flow, obtains the website's
temporary search key, and uses its job-search index with the same filters.
No paid search service or Firecrawl request is needed. Sessions remain in memory.
Manual login challenges raise an error without logging credentials or responses.

Search pages collect individual jobs rather than one result per company, so
multiple matching openings at the same employer are retained. Both queries must
complete, and overlapping job IDs are deduplicated. Jobs keep their real employer
and YC posting link. The shared title filter applies before insertion and email
delivery; YC keyword matching can also return jobs with unrelated titles.
Monitoring and daily reports include the combined `ycombinator_site` source.

To preview results without database job writes or emails:

```bash
python scrapers/ycombinator.py
```

### NVIDIA job search

NVIDIA uses Workday's public search endpoint with the saved filters and collects
all result pages. Requests for subsequent pages are spaced three seconds apart.
An HTTP 429 permits one retry per run, waiting at least 30 seconds and honoring
`Retry-After` up to 60 seconds. Longer requested waits end the direct attempt.
If direct collection fails, Firecrawl runs the same filtered Workday query from
the first page using an enhanced proxy. Set `FIRECRAWL_API_KEY` locally and on
Render. Successful direct searches do not use Firecrawl credits.

The fallback makes one Firecrawl scrape request with JavaScript actions, spaced
page requests, and a maximum of 10 result pages. It preserves job IDs and employer
links, verifies the filters and complete result count, and never combines partial
direct results with fallback results. A recovered run succeeds normally; if both
paths fail, monitoring receives the error. Incomplete results are never returned
as a successful scrape.

### HiringCafe job search

HiringCafe is included with the supplied classic-search filters: within 60 miles
of San Jose, fetched in the past two days, 0–3 years of experience, no security
clearance, and the supplied keyword and job-title queries. Results retain their
actual employers, and alerts are grouped by employer. The shared title filter
also applies.

Run the scraper alone without database writes or emails:

```bash
python scrapers/hiringcafe.py
```

The scraper uses Firecrawl's REST API with enhanced proxies to retrieve the
classic search's raw HTML. Set `FIRECRAWL_API_KEY` in the local `.env` and on
Render. No MCP connection or HiringCafe account is needed. It validates the
original filters and pagination against the embedded search data before returning
jobs. Application links can be direct employer URLs or HiringCafe's application
redirects.

Each results page makes one Firecrawl scrape request, with no automatic retries.
`HIRINGCAFE_MAX_PAGES` defaults to 10 to bound requests per run; exceeding this
limit raises an error rather than returning incomplete results. HTTP errors,
security-check pages, missing HTML and altered filters also raise errors for
monitoring. Requests use fresh results (`maxAge=0`) and disable cache storage.

### Google Jobs search

The Google Jobs aggregator search for project manager jobs since yesterday near
San Jose is disabled. Direct collection from this environment returns Google's
unusual-traffic challenge rather than job listings. No external search service
is configured. The separate Google careers scraper remains enabled.

### Jobright

Jobright reads its credentials from Supabase Vault on each run.
The scraper signs in using the account's existing password and reads its
recommendations with the saved account preferences. It does not edit filters,
like jobs, submit applications, or use paid job-search services. Pagination is
followed until the feed is empty, and the normal title filter applies before
database insertion and emails. Daily reports show this source as `Jobright`.
Links use Jobright's supplied employer/application URL, falling back to the
original posting URL. Some original postings are on another job board, such as
LinkedIn. The Jobright detail page is used only if no valid external URL is
available. Job IDs stay unchanged, so switching URLs does not create new jobs.

The Vault secret is named `jobright_credentials` and contains this JSON structure:

```json
{"email": "your_account_email", "password": "your_account_password"}
```

Migration `003_jobright_vault.sql` creates a fixed-name
`get_jobright_credentials()` function that only the backend service role can
execute. It returns this secret only; callers cannot request other Vault secrets.
Set `SUPABASE_URL` and `SUPABASE_SERVICE_ROLE_KEY` in the Render environment.
Jobright credentials are no longer read from environment variables. Update the
named secret in Supabase Vault to rotate the login details.

Passwords are encrypted in Vault and are not stored in `app_config` or job
records. Credentials are decrypted only for the backend request; credentials and
session cookies remain in memory for that run. Vault, authentication and request
failures trigger developer alerts without including secret values. A failed
login is never treated as an empty job search.

Run collection alone, without database writes or emails:

```bash
python scrapers/jobright.py
```

### Developer alerts and daily reports

`app_config` stores the developer email (`phaneendra1997@gmail.com`), report
timezone (`America/Los_Angeles`), and when delivery tracking began. Update this
single row in Supabase to change the recipient or timezone. These tables are
restricted to the backend key; anonymous clients cannot read or change them.

Every handled scraper, database, browser setup, or email failure triggers a
developer email. If database logging fails, email is still attempted. If SMTP
itself is unavailable, the failure is logged and printed; email cannot be
delivered through a broken SMTP service. The configured developer address above
is also the fallback if the config cannot be loaded.

The existing hourly run sends the previous day's report on its first run after
midnight Pacific. A database claim prevents overlapping runs from sending the
same report simultaneously. Missed reports are caught up on subsequent runs.
The format is:

```text
LinkedIn project manager: 12
Hiring cafe: 3
Amazon: 0

Total: 15
```

Counts represent jobs successfully emailed, grouped by source/search rather than
employer, and count a job once per batch regardless of how many recipients it
has. Failure alerts and report emails do not contribute to job counts. Tracking
starts with this migration; the first day may be partial. Existing jobs are
marked handled so the migration does not resend the database. New jobs whose
email fails stay pending and are retried by later runs.

SMTP and database writes cannot be committed atomically. If a process stops
after SMTP accepts an email but before recording success, a retry can resend it.

For a new environment, apply the migration once:

```bash
pip install 'psycopg[binary]'
python apply_migrations.py
```

The migration uses `DATABASE_URL` if set, otherwise `SUPABASE_URL` and
`DB_PASSWORD` for the direct Postgres connection. IPv4-only environments should
use the database connection string from Supabase's Connect panel.

Set `SUPABASE_SERVICE_ROLE_KEY` to a Supabase backend secret (`sb_secret_...`) or
legacy service-role key in both the local `.env` and the Render cron job's
environment. Keep it private. Deploy the updated requirements and code; the
existing hourly schedule can stay unchanged. No Codex automation is required.

Verification:

```bash
python -m playwright install chromium  # ServiceNow HTML parsing tests use Chromium
python -m unittest discover -s tests -v
python tests/verify_reporting_db.py  # optional live checks; fixtures roll back
python diagnose_hiringcafe.py  # run on Render to compare Chrome fingerprints; no DB writes or emails
```

### Contributing
- Fork the repository or create a new branch.
- Add more companies to the scraper if needed.
- Create a Pull Request (PR) to contribute your changes.

### Prerequisites
- A [Supabase](https://supabase.com) account to manage your database.
- A [Render.com](https://render.com) account to deploy the service.

### Setting Up Supabase
1. Sign up or log in to your [Supabase](https://supabase.com) account.
2. Create a new project and note down the `SUPABASE_URL` and `SUPABASE_KEY` from the project settings.
3. In the "Database" section, create the necessary tables and schemas for the project. You can execute the following SQL queries in the SQL editor of your [Supabase](https://supabase.com) project:

```sql
CREATE TABLE jobs (
    id TEXT PRIMARY KEY,
    title TEXT,
    location TEXT,
    url TEXT,
    added_at TIMESTAMP DEFAULT NOW(),
    company TEXT,
    source TEXT,
    posted_date TEXT
);

CREATE TABLE job_scraper_errors (
    id SERIAL PRIMARY KEY,  -- Automatically increments the error record ID
    scraper_name VARCHAR(255) NOT NULL,  -- Name of the scraper that failed
    error_message TEXT NOT NULL,  -- Error message or exception details
    timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP  -- Time when the error occurred
);
```

To run these queries:
1. Navigate to the "SQL" section in your Supabase dashboard.
2. Open the SQL editor and paste the above queries.
3. Click "Run" to execute the queries and create the tables.

### Running Locally
1. Create a Python virtual environment:
    ```bash
    python3 -m venv venv
    source venv/bin/activate  # On Windows: venv\Scripts\activate
    pip install -r requirements.txt
    ```

2. Create an `.env` file with the following key-value pairs:
    ```env
    SUPABASE_URL=urlfordb
    SUPABASE_KEY=keeyyy
    SUPABASE_SERVICE_ROLE_KEY=backend_secret_key
    DB_PASSWORD=pass
    EMAIL_ADDRESS=sender-email@gmail.com
    EMAIL_PASSWORD=your_app_email_password  # Refer: https://support.google.com/mail/answer/185833?hl=en
    EMAIL_RECIPIENT=email@gmail.com,yashumohan02@gmail.com  # Defaults to sender
    FIRECRAWL_API_KEY=your_firecrawl_api_key  # HiringCafe only
    ```

### Deploying on Render.com
1. Create an account on [Render.com](https://render.com) and link your GitHub repository.
2. Select the "Cron Job" service.
3. Configure the following settings:
    - **Build Command:** `./build.sh`
    - **Start Command:** `python3 main.py`
    - **Schedule:** `0 * * * *` (to send emails every hour)
4. Deploy the service.
