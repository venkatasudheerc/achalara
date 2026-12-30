#!/bin/sh
# Restore the database from a dump made by backup.sh (or by pg_dump -Fc).
# This REPLACES everything in the database. The backend and the market-data
# worker are stopped meanwhile, and started again however the restore ends.
#
#   ./restore.sh /srv/achalara-backups/achalara-2026-01-31.dump
set -eu

DUMP="${1:?give the path of the dump to restore}"
test -s "$DUMP" || { echo "No such dump: $DUMP" >&2; exit 1; }
cd "$(dirname "$0")"

printf 'This replaces the whole database with %s. Type "restore" to go on: ' "$DUMP"
read -r answer
[ "$answer" = "restore" ] || { echo "Stopped; nothing changed."; exit 1; }

ERRORS=$(mktemp)
# Whatever happens from here (an error, Ctrl-C), the site and the worker come back.
trap 'docker compose start backend md-worker >/dev/null; rm -f "$ERRORS"' EXIT
docker compose stop backend md-worker

# Grants are kept (no --no-privileges): md_reader's access to md, and the engine's to its
# views, come back with the data. A grant to a login this server does not have yet fails
# on its own and is reported below; the rest of the dump still restores.
STATUS=0
docker compose exec -T db sh -c 'pg_restore --clean --if-exists --no-owner -U "$POSTGRES_USER" -d "$POSTGRES_DB"' \
    < "$DUMP" 2> "$ERRORS" || STATUS=$?

docker compose start backend md-worker
if [ "$STATUS" -ne 0 ]; then
    echo
    echo "==================================================================="
    echo "pg_restore reported errors (exit $STATUS). The site and the worker are running again."
    echo "The data has restored; these parts did not:"
    echo "-------------------------------------------------------------------"
    grep -i "error" "$ERRORS" || cat "$ERRORS"
    echo "-------------------------------------------------------------------"
    echo "A grant to a login this server lacks (role \"...\" does not exist): create the login"
    echo "(sudo sh create-md-reader.sh, sudo sh create-saa-login.sh), then run this restore again."
    echo "==================================================================="
    exit "$STATUS"
fi
echo "Restored. Check the site, then sign in."
echo "If the portfolio engine is set up: sudo sh create-saa-login.sh (gives its tables back to its login)."
