-- Run only in a NEW, dedicated EventFlow Supabase project.
-- Replace the placeholder with a new private, randomly generated password before running.
-- If the role or schema already exists, stop and inspect; this script is first-run only.
BEGIN;
CREATE ROLE eventflow_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS
  PASSWORD 'REPLACE_WITH_YOUR_PRIVATE_RANDOM_PASSWORD';
CREATE SCHEMA eventflow AUTHORIZATION eventflow_app;
REVOKE ALL ON SCHEMA eventflow FROM PUBLIC, anon, authenticated;
GRANT CONNECT ON DATABASE postgres TO eventflow_app;
COMMIT;
-- Do not add eventflow to the exposed Data API schemas.
-- Use the Session pooler URI for this new role, with sslmode=require.
