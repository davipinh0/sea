\set ON_ERROR_STOP on

SELECT format('CREATE ROLE sea_keeper LOGIN PASSWORD %L',
              :'sea_keeper_password')
 WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'sea_keeper')
\gexec

SELECT format('ALTER ROLE sea_keeper WITH LOGIN PASSWORD %L',
              :'sea_keeper_password')
 WHERE EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'sea_keeper')
\gexec

SELECT format('GRANT CONNECT ON DATABASE %I TO sea_keeper',
              current_database())
\gexec

GRANT USAGE ON SCHEMA public TO sea_keeper;

GRANT SELECT ON integration_events TO sea_keeper;
GRANT SELECT, UPDATE, DELETE ON snapshot_scans TO sea_keeper;

GRANT EXECUTE ON FUNCTION pg_export_snapshot() TO sea_keeper;
