BEGIN;
CREATE EXTENSION IF NOT EXISTS supabase_vault WITH SCHEMA vault;

-- A fixed-name reader exposes only this integration's credentials. Clients
-- cannot choose another secret or access Vault through the public Data API.
CREATE OR REPLACE FUNCTION public.get_ycombinator_credentials()
RETURNS jsonb LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = '' AS $$
DECLARE secret_text text; credentials jsonb;
BEGIN
    SELECT decrypted_secret INTO secret_text FROM vault.decrypted_secrets
    WHERE name = 'ycombinator_credentials';
    IF secret_text IS NULL THEN
        RAISE EXCEPTION 'Y Combinator credentials are not configured in Vault';
    END IF;
    BEGIN
        credentials := secret_text::jsonb;
    EXCEPTION WHEN OTHERS THEN
        RAISE EXCEPTION 'Y Combinator Vault secret has invalid credential data';
    END;
    IF jsonb_typeof(credentials -> 'email') IS DISTINCT FROM 'string'
       OR jsonb_typeof(credentials -> 'password') IS DISTINCT FROM 'string'
       OR coalesce(credentials ->> 'email', '') = ''
       OR coalesce(credentials ->> 'password', '') = '' THEN
        RAISE EXCEPTION 'Y Combinator Vault secret has invalid credential data';
    END IF;
    RETURN jsonb_build_object('email', credentials ->> 'email', 'password', credentials ->> 'password');
END;
$$;
REVOKE ALL ON FUNCTION public.get_ycombinator_credentials() FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.get_ycombinator_credentials() TO service_role;
NOTIFY pgrst, 'reload schema';
COMMIT;
