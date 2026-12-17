#!/usr/bin/env bash
# Pull fresh data for both lead-gen dashboards and build their files.
#   $1 (optional): the email dashboard's sends state, as read with db_get as_file from refresh/woodpecker
# Writes dashboards/linkedin/linkedin_{weekly,accounts}.json, dashboards/email/email_{weekly,campaigns,accounts}.json
# and dashboards/email/state.json (to write back to refresh/woodpecker). See scripts/dashboards/REFRESH.md.
set -euo pipefail
cd "$(dirname "$0")/../.."
mkdir -p data
python3 scripts/dashboards/linkedin_weekly.py
python3 scripts/dashboards/woodpecker_weekly.py
python3 scripts/dashboards/instantly_weekly.py
python3 scripts/dashboards/build_email_files.py ${1:+--state "$1"} --state-out dashboards/email/state.json
