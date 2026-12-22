-- Gives Hisaab a runtime role that can use rows but cannot change the schema.
-- Run once as the database owner (on Neon: the SQL editor), then set on the server:
--   DATABASE_URL            = the hisaab_app role below
--   MIGRATION_DATABASE_URL  = the owner role, used only to migrate at start-up
-- Replace the password first. Do not commit the real one.

CREATE ROLE hisaab_app LOGIN PASSWORD 'REPLACE_ME' NOSUPERUSER NOCREATEDB NOCREATEROLE;
GRANT USAGE ON SCHEMA public TO hisaab_app;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO hisaab_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO hisaab_app;

-- Tables that later migrations create get the same rights automatically.
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO hisaab_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO hisaab_app;

-- The security log is append-only for the app: a break-in through the app cannot rewrite history.
REVOKE UPDATE, DELETE ON audit_events FROM hisaab_app;
REVOKE INSERT, UPDATE, DELETE ON alembic_version FROM hisaab_app;
