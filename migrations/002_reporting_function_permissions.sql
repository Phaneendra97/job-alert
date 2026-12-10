BEGIN;
-- Supabase default privileges can grant these roles directly, independently
-- of PUBLIC. Revoke both paths on installations that already applied 001.
REVOKE ALL ON FUNCTION public.record_job_email_delivery(text[], text, text) FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION public.daily_job_email_totals(date, text) FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION public.claim_daily_job_report(date, text) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.record_job_email_delivery(text[], text, text) TO service_role;
GRANT EXECUTE ON FUNCTION public.daily_job_email_totals(date, text) TO service_role;
GRANT EXECUTE ON FUNCTION public.claim_daily_job_report(date, text) TO service_role;
NOTIFY pgrst, 'reload schema';
COMMIT;
