#!/bin/zsh
# The plaid-raw branch against your local database (pms_dev), scheduler off, port 8003.
cd "$(dirname "$0")/backend"
set -a; . "/Users/sai/Documents/Github 2/Achalara/backend/.env"; set +a
export SCHEDULER_ENABLED=false
unset MD_DATABASE_URL MD_READ_DATABASE_URL
exec "/Users/sai/Documents/Github 2/Achalara/backend/venv/bin/uvicorn" app.main:app --port 8003
