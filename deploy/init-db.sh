#!/bin/sh
set -eu
APP_DB_PASSWORD=$(cat /run/secrets/inventory_db_password)
export APP_DB_PASSWORD
psql --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" -v ON_ERROR_STOP=1 <<'SQL'
\getenv app_password APP_DB_PASSWORD
CREATE ROLE inventory LOGIN PASSWORD :'app_password' NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION;
ALTER DATABASE inventory OWNER TO inventory;
ALTER SCHEMA public OWNER TO inventory;
REVOKE ALL ON DATABASE inventory FROM PUBLIC;
SQL
unset APP_DB_PASSWORD
