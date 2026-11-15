#!/bin/sh
set -eu

# The PostgreSQL entrypoint only prepares empty volumes. This job also upgrades
# the existing development cluster without replacing its tournament database.
if ! psql --no-psqlrc --quiet --dbname postgres --set=ON_ERROR_STOP=1 \
    >/dev/null 2>&1 <<'SQL'
SET log_statement = 'none';
SET log_min_error_statement = 'panic';
\getenv chat_password CHAT_DB_PASSWORD

SELECT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'chat') AS role_exists \gset
\if :role_exists
    SELECT rolcanlogin AND NOT (rolsuper OR rolcreatedb OR rolcreaterole
        OR rolreplication OR rolbypassrls)
        AND NOT EXISTS (
            SELECT 1 FROM pg_auth_members WHERE roleid = pg_roles.oid OR member = pg_roles.oid
        ) AS role_is_safe
    FROM pg_roles WHERE rolname = 'chat' \gset
    \if :role_is_safe
    \else
        DO $$ BEGIN RAISE EXCEPTION 'Existing chat role has incompatible privileges'; END $$;
    \endif
\else
    CREATE ROLE chat WITH LOGIN PASSWORD :'chat_password'
        NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
\endif

SELECT EXISTS (SELECT 1 FROM pg_database WHERE datname = 'chat_db') AS database_exists \gset
\if :database_exists
    SELECT pg_get_userbyid(datdba) = 'chat' AS owner_is_safe
    FROM pg_database WHERE datname = 'chat_db' \gset
    \if :owner_is_safe
    \else
        DO $$ BEGIN RAISE EXCEPTION 'Existing chat database has incompatible ownership'; END $$;
    \endif
\else
    CREATE DATABASE chat_db OWNER chat;
\endif

REVOKE CONNECT, TEMPORARY ON DATABASE chat_db FROM PUBLIC;
GRANT CONNECT ON DATABASE chat_db TO chat;
SQL
then
    echo 'Chat database provisioning failed; check admin credentials, role privileges and database ownership.' >&2
    exit 1
fi

psql --no-psqlrc --quiet --dbname chat_db --set=ON_ERROR_STOP=1 <<'SQL'
ALTER SCHEMA public OWNER TO chat;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
SQL

echo 'Chat database is provisioned.'
