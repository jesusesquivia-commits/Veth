# Veth automations

## Woodpecker → GoHighLevel sync

`scripts/woodpecker_to_ghl.py` copies every Woodpecker prospect marked **Interested**
into GoHighLevel as a contact (source `Woodpecker`) and tags it `woodpecker-interested`.
Contacts that already have the tag are skipped, so each lead is sent once.

Runs every 30 minutes via `.github/workflows/woodpecker-to-ghl.yml`, or manually from the Actions tab.

**Setup (repo Settings → Secrets and variables → Actions):**

| Secret | Value |
|---|---|
| `WOODPECKER_API_KEY` | Woodpecker → Marketplace → Integrations → API keys |
| `GHL_TOKEN` | GHL Private Integration Token (scopes: contacts read + write) |
| `GHL_LOCATION_ID` | GHL sub-account (location) ID |

Optional variables: `GHL_TAG` (default `woodpecker-interested`), `WOODPECKER_CAMPAIGNS` (comma-separated campaign IDs).

Local run: `WOODPECKER_API_KEY=… GHL_TOKEN=… GHL_LOCATION_ID=… python scripts/woodpecker_to_ghl.py --dry-run`

**First run:** Actions → "Woodpecker → GoHighLevel sync" → Run workflow → tick *Dry run* → check the log, then run again without it.

## Lead-gen dashboards

Two Claude dashboards track lead generation week over week (last full Mon–Sun week vs the one before) and suggest what to improve:

- **LinkedIn Ads** (`dashboards/linkedin/index.html`): built from the LinkedIn Marketing API with the access token saved as a network secret for `api.linkedin.com` on the cloud environment (the proxy adds it; elsewhere set `LINKEDIN_TOKEN`). Refresh with `python scripts/dashboards/linkedin_weekly.py`, then upload `dashboards/linkedin/linkedin_weekly.json` and `linkedin_accounts.json` (every ad account the token reaches, active or not) to the dashboard.
- **Cold email** (`dashboards/email/index.html`): built from the Woodpecker API for every `WOODPECKER_KEY_<ACCOUNT>` key and the Instantly API v2 for every `INSTANTLY_KEY_<ACCOUNT>` key, refreshed weekly by a scheduled Claude task.

Email refresh, by hand:

```
python scripts/dashboards/woodpecker_weekly.py      # -> data/email_weekly.json
python scripts/dashboards/instantly_weekly.py       # -> data/instantly_weekly.json
python scripts/dashboards/build_email_files.py      # -> dashboards/email/email_{weekly,campaigns,accounts}.json
```

then upload the three JSON files to the email dashboard and point its datasets at them. Weekly refreshes run automatically: see `scripts/dashboards/REFRESH.md`. Instantly reports sends per day; Woodpecker only exposes lifetime campaign totals, so its
weekly *emails sent* is worked out by comparing each campaign's total with the previous refresh, kept in the email dashboard's own database (`refresh/woodpecker`), not in git.
Set `WP_DETAIL_WORKERS=1` if an account keeps hitting Woodpecker's 409 "too many requests".
