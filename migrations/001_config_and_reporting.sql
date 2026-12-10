BEGIN;

CREATE TABLE IF NOT EXISTS public.app_config (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    dev_email text NOT NULL CHECK (dev_email !~ '[\r\n]' AND dev_email LIKE '%@%'),
    report_timezone text NOT NULL DEFAULT 'America/Los_Angeles',
    reporting_started_at timestamptz NOT NULL DEFAULT now()
);
INSERT INTO public.app_config (singleton, dev_email)
VALUES (true, 'phaneendra1997@gmail.com')
ON CONFLICT (singleton) DO NOTHING;

-- Historical jobs predate delivery tracking. Mark them as handled so this
-- migration does not resend the entire database; new jobs start unsent.
ALTER TABLE public.jobs ADD COLUMN IF NOT EXISTS email_sent_at timestamptz DEFAULT now();
ALTER TABLE public.jobs ALTER COLUMN email_sent_at DROP DEFAULT;
CREATE INDEX IF NOT EXISTS jobs_pending_email_idx ON public.jobs (source, id)
WHERE email_sent_at IS NULL;

CREATE TABLE IF NOT EXISTS public.job_email_deliveries (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    source text NOT NULL,
    company text NOT NULL,
    job_count integer NOT NULL CHECK (job_count > 0),
    sent_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS job_email_deliveries_sent_idx ON public.job_email_deliveries (sent_at);

CREATE TABLE IF NOT EXISTS public.daily_job_reports (
    report_date date NOT NULL,
    report_timezone text NOT NULL,
    status text NOT NULL CHECK (status IN ('sending', 'sent', 'pending')),
    claim_token uuid NOT NULL,
    claimed_at timestamptz NOT NULL DEFAULT now(),
    sent_at timestamptz,
    PRIMARY KEY (report_date, report_timezone)
);

-- Only this backend's service-role key may read or write these tables/functions.
ALTER TABLE public.app_config ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.job_email_deliveries ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.daily_job_reports ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.app_config, public.job_email_deliveries, public.daily_job_reports FROM anon, authenticated;
GRANT ALL ON public.app_config, public.job_email_deliveries, public.daily_job_reports TO service_role;

CREATE OR REPLACE FUNCTION public.record_job_email_delivery(p_job_ids text[], p_source text, p_company text)
RETURNS integer LANGUAGE plpgsql SET search_path = public AS $$
DECLARE delivered integer;
BEGIN
    WITH changed AS (
        UPDATE public.jobs SET email_sent_at = now()
        WHERE id = ANY(p_job_ids) AND source = p_source AND company = p_company
          AND email_sent_at IS NULL
        RETURNING id
    ) SELECT count(*) INTO delivered FROM changed;
    IF delivered > 0 THEN
        INSERT INTO public.job_email_deliveries (source, company, job_count)
        VALUES (p_source, p_company, delivered);
    END IF;
    RETURN delivered;
END;
$$;

CREATE OR REPLACE FUNCTION public.daily_job_email_totals(p_report_date date, p_timezone text)
RETURNS TABLE(source text, job_count bigint) LANGUAGE sql STABLE SET search_path = public AS $$
    SELECT d.source, sum(d.job_count)::bigint FROM public.job_email_deliveries d
    WHERE d.sent_at >= (p_report_date::timestamp AT TIME ZONE p_timezone)
      AND d.sent_at < ((p_report_date + 1)::timestamp AT TIME ZONE p_timezone)
    GROUP BY d.source ORDER BY d.source;
$$;

CREATE OR REPLACE FUNCTION public.claim_daily_job_report(p_report_date date, p_timezone text)
RETURNS uuid LANGUAGE plpgsql SET search_path = public AS $$
DECLARE token uuid := gen_random_uuid(); claimed uuid;
BEGIN
    INSERT INTO public.daily_job_reports AS r
        (report_date, report_timezone, status, claim_token, claimed_at)
    VALUES (p_report_date, p_timezone, 'sending', token, now())
    ON CONFLICT (report_date, report_timezone) DO UPDATE
      SET status = 'sending', claim_token = token, claimed_at = now()
      WHERE r.status = 'pending' OR (r.status = 'sending' AND r.claimed_at < now() - interval '15 minutes')
    RETURNING claim_token INTO claimed;
    RETURN claimed;
END;
$$;

REVOKE ALL ON FUNCTION public.record_job_email_delivery(text[], text, text) FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION public.daily_job_email_totals(date, text) FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION public.claim_daily_job_report(date, text) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.record_job_email_delivery(text[], text, text) TO service_role;
GRANT EXECUTE ON FUNCTION public.daily_job_email_totals(date, text) TO service_role;
GRANT EXECUTE ON FUNCTION public.claim_daily_job_report(date, text) TO service_role;

NOTIFY pgrst, 'reload schema';
COMMIT;
