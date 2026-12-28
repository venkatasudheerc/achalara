-- The portfolio engine's own database login, and the saa schema it owns.
-- Run with psql as the database's owner, giving three variables:
--   psql -v engine=saa_engine -v pw=<password> -v db=<database> -f create_login.sql
-- On the server: deploy/create-saa-login.sh. Safe to run again: it only sets the
-- password and gives the login back what it owns (a restore made with
-- --no-owner hands the saa schema's tables to the database's owner).
--
-- The login owns saa and may do anything there. It gets nothing in public or
-- perf, where client data lives, and in md only the views marked for it (each
-- such view's comment starts "For the portfolio engine"; md's migration grants
-- them too, so either can come first). It cannot create schemas, databases or roles.
\set ON_ERROR_STOP on

SELECT format(
  CASE WHEN EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'engine')
       THEN 'ALTER ROLE %I LOGIN PASSWORD %L NOSUPERUSER NOCREATEDB NOCREATEROLE'
       ELSE 'CREATE ROLE %I LOGIN PASSWORD %L NOSUPERUSER NOCREATEDB NOCREATEROLE' END,
  :'engine', :'pw') \gexec

GRANT CONNECT ON DATABASE :"db" TO :"engine";
CREATE SCHEMA IF NOT EXISTS saa AUTHORIZATION :"engine";
ALTER SCHEMA saa OWNER TO :"engine";
-- No search path of its own: every name it uses carries its schema, and a default of saa
-- would make Alembic read the tables back without one.
ALTER ROLE :"engine" RESET search_path;
REVOKE ALL ON SCHEMA public FROM :"engine";

-- Give back what a restore handed to the database's owner.
SELECT format('ALTER TABLE saa.%I OWNER TO %I', tablename, :'engine')
FROM pg_tables WHERE schemaname = 'saa' AND tableowner <> :'engine' \gexec
SELECT format('ALTER VIEW saa.%I OWNER TO %I', viewname, :'engine')
FROM pg_views WHERE schemaname = 'saa' AND viewowner <> :'engine' \gexec
SELECT format('ALTER MATERIALIZED VIEW saa.%I OWNER TO %I', matviewname, :'engine')
FROM pg_matviews WHERE schemaname = 'saa' AND matviewowner <> :'engine' \gexec
SELECT format('ALTER SEQUENCE saa.%I OWNER TO %I', s.relname, :'engine')
FROM pg_class s JOIN pg_namespace n ON n.oid = s.relnamespace
WHERE n.nspname = 'saa' AND s.relkind = 'S'
  AND pg_get_userbyid(s.relowner) <> :'engine'
  AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.objid = s.oid AND d.deptype IN ('a', 'i')) \gexec

-- Market data: only the views marked for the engine, never md's tables.
SELECT format('GRANT USAGE ON SCHEMA md TO %I', :'engine')
WHERE to_regnamespace('md') IS NOT NULL \gexec
SELECT format('GRANT SELECT ON md.%I TO %I', c.relname, :'engine')
FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'md' AND c.relkind IN ('v', 'm')
  AND obj_description(c.oid, 'pg_class') LIKE 'For the portfolio engine%' \gexec
