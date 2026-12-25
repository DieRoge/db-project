-- Only for the first initialization of the mura database.
\set ON_ERROR_STOP on
\getenv app_password DB_PASSWORD
BEGIN;
CREATE ROLE mura_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION
    PASSWORD :'app_password';
REVOKE ALL ON DATABASE mura FROM PUBLIC;
GRANT CONNECT ON DATABASE mura TO mura_app;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO mura_app;
-- The owner explicitly grants EXECUTE in each future migration.
ALTER DEFAULT PRIVILEGES REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC;
COMMIT;
