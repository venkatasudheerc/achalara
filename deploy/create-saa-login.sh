#!/bin/sh
# Create (or update the password of) the portfolio engine's database login, and
# the saa schema it owns. It reads nothing in public or perf.
# Run once per server from deploy/, after SAA_ENGINE_PASSWORD is set in .env
# (SAA_ENGINE_USER is optional; it defaults to saa_engine):
#   sudo sh create-saa-login.sh
# Run it again after a restore (restore.sh says so): it gives the login back
# the tables it owns. docker-compose.yml builds SAA_DATABASE_URL from the same
# name and password. The password is read from .env and written nowhere else.
set -eu
cd "$(dirname "$0")"
setting() { grep "^$1=" .env | tail -n 1 | cut -d= -f2- || true; }
ENGINE=$(setting SAA_ENGINE_USER); ENGINE=${ENGINE:-saa_engine}
PASSWORD=$(setting SAA_ENGINE_PASSWORD)
OWNER=$(setting POSTGRES_USER); OWNER=${OWNER:-achalara}
DB=$(setting POSTGRES_DB); DB=${DB:-achalara}
READER=$(setting MD_READER_USER); READER=${READER:-md_reader}
if [ -z "$PASSWORD" ]; then
    echo "Set SAA_ENGINE_PASSWORD in deploy/.env first." >&2
    exit 1
fi
case "$PASSWORD" in
    *[!A-Za-z0-9]*)
        echo "SAA_ENGINE_PASSWORD: letters and digits only (it sits inside a database address)." >&2
        exit 1 ;;
esac
case "$ENGINE" in
    "$OWNER" | "$READER" | *[!a-z0-9_]* | [0-9]*)
        echo "SAA_ENGINE_USER: lower-case letters, digits and _, not another login's name." >&2
        exit 1 ;;
esac
# The password goes to psql on standard input (printf is the shell's own, so it starts no
# process): on the command line, ps could show it.
{ printf '\\set pw %s\n' "'$PASSWORD'"; cat ../saa/sql/create_login.sql; } \
    | docker compose exec -T db psql -q -U "$OWNER" -d "$DB" -v engine="$ENGINE" -v db="$DB"
echo "$ENGINE is ready (owns saa, reads nothing in public or perf)."
echo "Then: sudo docker compose run --rm saa migrate && sudo docker compose run --rm saa status"
