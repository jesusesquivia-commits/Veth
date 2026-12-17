# Weekly dashboard refresh (runbook for the scheduled Claude session)

Both dashboards are Claude "Data" artifacts whose numbers come from attached JSON files.
Each refresh pulls new data, uploads the files and points each dataset at the new upload.

| Dashboard | Artifact slug | Dataset → file |
|---|---|---|
| LinkedIn Ads | `dbce201b-a40e-407d-84f9-b4f05e49dc43` | `datasets/li_raw` → `dashboards/linkedin/linkedin_weekly.json`, `datasets/li_accounts_list` → `dashboards/linkedin/linkedin_accounts.json` |
| Cold email | `9e097379-5a25-498f-ba99-28f9b369a4b7` | `datasets/em_weekly` → `email_weekly.json`, `datasets/em_campaigns` → `email_campaigns.json`, `datasets/em_accounts` → `email_accounts.json` (all in `dashboards/email/`) |

Credentials come from the cloud environment: `WOODPECKER_KEY_*` and `INSTANTLY_KEY_*` variables, and the LinkedIn token as a
network secret for `api.linkedin.com` (the proxy adds it; the scripts send no token of their own).

Steps:

1. Read the email sends state: `db_get` slug `9e097379-…`, path `refresh/woodpecker`, `as_file: true`. Note the file path and the document's version.
2. Run `scripts/dashboards/refresh.sh <that file path>` (takes ~15 minutes; it retries Woodpecker 409s itself). Instantly workspaces without a paid plan (HTTP 402) or with a bad key (401) are reported as failed and left out; the rest still build.
   If the LinkedIn pull fails with 401, the access token has expired: skip the LinkedIn upload and say so in the report.
3. `upload_asset` the two LinkedIn files to `dbce201b-…` and the three email files to `9e097379-…`.
4. For each dataset: `db_get` it for its version, then `db_write` op `update` with `ifVersion`,
   data `{"source": {"url": "<new /_blob/ url>"}, "updated": {"at": "<now, ISO with Z>", "by": "Weekly refresh"}}`.
5. Write `dashboards/email/state.json` back with `db_write_files` op `set`, path `refresh/woodpecker`, `ifVersion` from step 1.
6. Report: last full week vs the week before for LinkedIn (lead-form leads, spend, cost per lead) and email
   (positive replies, replies, emails sent once available), plus Woodpecker and Instantly accounts that failed (with the reason: invalid key, API access denied, no paid plan). Numbers come from the built files.
