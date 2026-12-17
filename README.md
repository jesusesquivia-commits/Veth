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

## Weekly campaign check → Slack

`scripts/weekly_campaign_check.py` posts a Slack message every Monday listing the campaigns that need a decision:

| Source | Flags |
|---|---|
| **LinkedIn Ads** | out of budget (campaign, group or account), end date reached or ended this week, billing hold, ending in the next 7 days, 90%+ of total budget spent. Plus last week's spend, clicks and leads. Only campaigns that spent in the last 30 days are checked. |
| **Woodpecker** | newly completed, paused or stopped (including Bounce Shield auto-pauses), running campaigns with an empty queue. Plus last week's sent, replies and interested. |
| **Instantly** | completed, paused, blocked (account suspended, unhealthy mailboxes, bounce protect), active campaigns that have contacted every lead. Plus last week's sends and replies. |

With an agency HQ key, every client account is checked and each campaign shows its client's name. If one client can't be read, the message lists it under "Couldn't check these accounts" and the others still run. Each section shows up to 25 campaigns; the full list is in the GitHub Actions log.
Each campaign name links to the campaign in LinkedIn Campaign Manager or Instantly.
Woodpecker and Instantly don't report *when* a campaign ended, so the workflow keeps last week's statuses as an artifact (`campaign-check-state`). On the first run, completed campaigns are only counted. From the second run on, the message lists what changed that week.

Runs Mondays 12:37 UTC via `.github/workflows/weekly-campaign-check.yml`, or manually from the Actions tab.

**Setup (repo Settings → Secrets and variables → Actions):**

| Secret | Value |
|---|---|
| `SLACK_WEBHOOK_URL` | Slack incoming webhook for the channel or DM that gets the reminder |
| `LINKEDIN_ACCESS_TOKEN` | LinkedIn token with `r_ads` + `r_ads_reporting` (lasts 60 days), **or** `LINKEDIN_CLIENT_ID` + `LINKEDIN_CLIENT_SECRET` + `LINKEDIN_REFRESH_TOKEN` to refresh it automatically |
| `WOODPECKER_API_KEY` | API key from your Woodpecker **agency HQ** account (Add-ons → API & Integrations → API keys). One HQ key checks every active client account. A client-account key checks only that account. |
| `INSTANTLY_API_KEY` | Instantly API v2 key (scope `campaigns:read`). Several workspaces: `Workspace A=key1,Workspace B=key2` |

Optional variables: `SLACK_MENTION` (e.g. `<@U012ABC>` to ping you), `LINKEDIN_ACCOUNT_IDS` (comma-separated ad account IDs to limit the check).
A source without credentials is skipped and marked "not configured" in the message.

Local run: `LINKEDIN_ACCESS_TOKEN=… WOODPECKER_API_KEY=… INSTANTLY_API_KEY=… python scripts/weekly_campaign_check.py --dry-run`

**First run:** Actions → "Weekly campaign check -> Slack" → Run workflow → tick *Dry run* → read the report in the log, then run again without it.
