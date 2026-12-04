\set ON_ERROR_STOP on

SELECT format('CREATE ROLE sea_dispatcher LOGIN PASSWORD %L',
              :'sea_dispatcher_password')
 WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'sea_dispatcher')
\gexec

SELECT format('ALTER ROLE sea_dispatcher WITH LOGIN PASSWORD %L',
              :'sea_dispatcher_password')
 WHERE EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'sea_dispatcher')
\gexec

SELECT format('GRANT CONNECT ON DATABASE %I TO sea_dispatcher',
              current_database())
\gexec

GRANT USAGE ON SCHEMA public TO sea_dispatcher;

GRANT SELECT                       ON integration_events    TO sea_dispatcher;
GRANT SELECT, UPDATE               ON webhook_subscriptions TO sea_dispatcher;
GRANT INSERT, SELECT, UPDATE       ON webhook_deliveries    TO sea_dispatcher;
GRANT USAGE                        ON SEQUENCE webhook_deliveries_delivery_id_seq TO sea_dispatcher;
GRANT SELECT                       ON webhook_secrets       TO sea_dispatcher;
