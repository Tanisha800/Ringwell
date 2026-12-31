-- Runs once, when the PostgreSQL data volume is empty.
--
-- ringwell_owner owns the databases and runs migrations.
-- ringwell_app is used by the running app. It owns nothing, so it cannot
-- change tables or switch off row-level security.

\getenv owner_password DB_OWNER_PASSWORD
\getenv app_password DB_APP_PASSWORD

CREATE ROLE ringwell_owner LOGIN
    NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS
    PASSWORD :'owner_password';

CREATE ROLE ringwell_app LOGIN
    NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS
    PASSWORD :'app_password';

CREATE DATABASE ringwell OWNER ringwell_owner;
CREATE DATABASE ringwell_test OWNER ringwell_owner;

-- By default every role can connect to every database. Allow only the app role.
REVOKE ALL ON DATABASE ringwell, ringwell_test FROM PUBLIC;
GRANT CONNECT ON DATABASE ringwell, ringwell_test TO ringwell_app;
