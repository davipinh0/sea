\set ON_ERROR_STOP on

SELECT format('CREATE ROLE sea_publisher LOGIN PASSWORD %L',
              :'sea_publisher_password')
 WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'sea_publisher')
\gexec

SELECT format('ALTER ROLE sea_publisher WITH LOGIN PASSWORD %L',
              :'sea_publisher_password')
 WHERE EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'sea_publisher')
\gexec

SELECT format('GRANT CONNECT ON DATABASE %I TO sea_publisher',
              current_database())
\gexec

GRANT USAGE ON SCHEMA public TO sea_publisher;

GRANT SELECT                 ON integration_events       TO sea_publisher;
GRANT SELECT                 ON inventory                TO sea_publisher;
GRANT SELECT                 ON items                    TO sea_publisher;
GRANT SELECT                 ON bins                     TO sea_publisher;
GRANT SELECT                 ON warehouses               TO sea_publisher;
GRANT SELECT, UPDATE         ON channels                 TO sea_publisher;
GRANT SELECT, INSERT, UPDATE ON channel_availability     TO sea_publisher;
GRANT SELECT, UPDATE         ON channel_recompute_state  TO sea_publisher;
GRANT USAGE                  ON SEQUENCE channel_availability_version_seq TO sea_publisher;
