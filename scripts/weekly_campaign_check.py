#!/usr/bin/env python3
"""Weekly campaign check: LinkedIn Ads, Woodpecker and Instantly -> Slack.

Posts one Slack message that lists the campaigns needing a decision:

  LinkedIn Ads  out of budget (campaign, group or account budget hold), end date
                reached, ended in the last 7 days, billing hold, ending in the
                next 7 days, or close to spending their total budget. Plus last
                week's spend, impressions, clicks and leads.
  Woodpecker    campaigns that completed, stopped or paused (Bounce Shield
                included), and running campaigns with no prospects left in the
                queue. Plus last week's sent / replies / interested.
  Instantly     campaigns that completed, paused, or are blocked (account
                suspended, unhealthy mailboxes, bounce protect), and active
                campaigns that have contacted every lead. Plus last week's sends.

Woodpecker and Instantly don't say *when* a campaign completed, so the script
keeps a small state file (statuses and counters from the last run) to tell what
changed this week. Without it (first run) it reports everything it finds.

Environment variables (a source with no credentials is skipped):
  SLACK_WEBHOOK_URL          Slack incoming webhook (required unless --dry-run)
  SLACK_MENTION              optional, e.g. <@U012ABC> to ping someone
  LINKEDIN_ACCESS_TOKEN      token with r_ads + r_ads_reporting, or instead:
  LINKEDIN_CLIENT_ID / LINKEDIN_CLIENT_SECRET / LINKEDIN_REFRESH_TOKEN
  LINKEDIN_ACCOUNT_IDS       optional, comma-separated ad account IDs to limit the check
  LINKEDIN_VERSION           optional, LinkedIn-Version header (default below)
  WOODPECKER_API_KEY         agency HQ key (checks every active client account), a single
                             account key, or several as "Client A=key1,Client B=key2"
  INSTANTLY_API_KEY          one key, or several as "Workspace A=key1,Workspace B=key2"

Usage:
  python scripts/weekly_campaign_check.py --dry-run          # print the message, post nothing
  python scripts/weekly_campaign_check.py --state state.json # post to Slack, remember statuses
"""
import argparse
import datetime as dt
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

USER_AGENT = "veth-weekly-campaign-check/1.0"
LINKEDIN_API = "https://api.linkedin.com/rest"
LINKEDIN_VERSION = "202611"
WOODPECKER_API = "https://api.woodpecker.co/rest"
INSTANTLY_API = "https://api.instantly.ai/api/v2"

WINDOW_DAYS = 7          # "this week"
RECENT_DAYS = 30         # LinkedIn: ignore campaigns with no spend in this many days
BUDGET_WARN = 0.9        # LinkedIn: warn when lifetime spend reaches 90% of total budget
MAX_LINES = 25           # per section, the rest is summarised as "+N more"

NOW = dt.datetime.now(dt.timezone.utc)
TODAY = NOW.date()
WEEK_START = TODAY - dt.timedelta(days=WINDOW_DAYS)


# --------------------------------------------------------------------------- helpers

def http(method, url, headers=None, body=None, form=None, retries=3):
    headers = {"Accept": "application/json", "User-Agent": USER_AGENT, **(headers or {})}
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    elif form is not None:
        data = urllib.parse.urlencode(form).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    for attempt in range(retries + 1):
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                raw = resp.read()
                if not raw.strip():
                    return None
                try:
                    return json.loads(raw)
                except ValueError:
                    return raw.decode(errors="replace")
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 504) and attempt < retries:
                time.sleep(2 ** (attempt + 1))
                continue
            detail = e.read().decode(errors="replace")[:300]
            raise RuntimeError(f"HTTP {e.code} from {url.split('?')[0]}: {detail}") from None


def keys_from_env(name):
    """'key' or 'Label A=key1,Label B=key2' -> [(label, key), ...]"""
    raw = os.environ.get(name, "").strip()
    out = []
    for part in filter(None, (p.strip() for p in raw.split(","))):
        label, sep, key = part.rpartition("=")
        out.append((label.strip() if sep else "", key.strip() if sep else part))
    return out


def esc(text):
    """Escape text for Slack mrkdwn."""
    return str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def link(url, text):
    return f"<{url}|{esc(text)}>" if url else esc(text)


def money(amount, currency):
    symbol = {"USD": "$", "EUR": "€", "GBP": "£"}.get(currency)
    return f"{symbol}{amount:,.0f}" if symbol else f"{amount:,.0f} {currency}"


def num(n):
    return f"{int(n or 0):,}"


def plural(n, word, many=None):
    return f"{num(n)} {word if int(n or 0) == 1 else many or word + 's'}"


def ms_to_date(ms):
    return dt.datetime.fromtimestamp(ms / 1000, dt.timezone.utc).date() if ms else None


def fmt_date(d):
    return d.strftime("%b %-d") if d else "?"


class Section:
    """A titled list of Slack lines, capped at MAX_LINES."""

    def __init__(self, title):
        self.title = title
        self.lines = []
        self.older = 0  # unchanged since last week, summarised as a count
        self.older_note = "more unchanged since last week"

    def add(self, line):
        self.lines.append(line)

    def render(self):
        if not self.lines and not self.older:
            return []
        out = [f"*{self.title}* ({len(self.lines) + self.older})"]
        out += [f"• {l}" for l in self.lines[:MAX_LINES]]
        if len(self.lines) > MAX_LINES:
            out.append(f"• _+{len(self.lines) - MAX_LINES} more (full list in the GitHub Actions log)_")
        if self.older:
            out.append(f"• _{self.older} {self.older_note}_")
        return out


# --------------------------------------------------------------------------- LinkedIn Ads

def linkedin_token():
    token = os.environ.get("LINKEDIN_ACCESS_TOKEN")
    if token:
        return token
    cid, secret, refresh = (os.environ.get(k) for k in
                            ("LINKEDIN_CLIENT_ID", "LINKEDIN_CLIENT_SECRET", "LINKEDIN_REFRESH_TOKEN"))
    if cid and secret and refresh:
        res = http("POST", "https://www.linkedin.com/oauth/v2/accessToken", form={
            "grant_type": "refresh_token", "refresh_token": refresh,
            "client_id": cid, "client_secret": secret})
        return res["access_token"]
    return None


class LinkedIn:
    def __init__(self, token):
        self.headers = {
            "Authorization": f"Bearer {token}",
            "LinkedIn-Version": os.environ.get("LINKEDIN_VERSION") or LINKEDIN_VERSION,
            "X-Restli-Protocol-Version": "2.0.0",
        }

    def get(self, path, query):
        # Rest.li 2.0 query syntax: parentheses and commas stay as-is, values are URL-encoded.
        return http("GET", f"{LINKEDIN_API}/{path}?{query}", self.headers) or {}

    def paged(self, path, query):
        token = None
        while True:
            q = query + (f"&pageToken={urllib.parse.quote(token)}" if token else "")
            res = self.get(path, q)
            yield from res.get("elements", [])
            token = (res.get("metadata") or {}).get("nextPageToken")
            if not token:
                break

    def accounts(self):
        wanted = {a.strip() for a in os.environ.get("LINKEDIN_ACCOUNT_IDS", "").split(",") if a.strip()}
        for a in self.paged("adAccounts", "q=search&search=(status:(values:List(ACTIVE)))&pageSize=1000"):
            if a.get("test") or (wanted and str(a["id"]) not in wanted):
                continue
            yield a

    def campaigns(self, account_id):
        return self.paged(f"adAccounts/{account_id}/adCampaigns",
                          "q=search&search=(status:(values:List(ACTIVE,COMPLETED)))&pageSize=1000")

    def analytics(self, start, end=None, account_id=None, campaign_ids=None):
        """{campaign_id: metrics} for the date range (end inclusive, default today)."""
        end = end or TODAY
        rng = (f"(start:(year:{start.year},month:{start.month},day:{start.day}),"
               f"end:(year:{end.year},month:{end.month},day:{end.day}))")
        q = (f"q=analytics&pivot=CAMPAIGN&timeGranularity=ALL&dateRange={rng}"
             "&fields=pivotValues,impressions,clicks,costInLocalCurrency,oneClickLeads,externalWebsiteConversions")
        out = {}
        batches = [None] if account_id else [campaign_ids[i:i + 20] for i in range(0, len(campaign_ids), 20)]
        for batch in batches:
            if account_id:
                urns = urllib.parse.quote(f"urn:li:sponsoredAccount:{account_id}", safe="")
                filt = f"&accounts=List({urns})"
            else:
                urns = ",".join(urllib.parse.quote(f"urn:li:sponsoredCampaign:{c}", safe="") for c in batch)
                filt = f"&campaigns=List({urns})"
            for row in self.get("adAnalytics", q + filt).get("elements", []):
                cid = int(row["pivotValues"][0].rsplit(":", 1)[1])
                out[cid] = {
                    "spend": float(row.get("costInLocalCurrency") or 0),
                    "impressions": row.get("impressions") or 0,
                    "clicks": row.get("clicks") or 0,
                    "leads": row.get("oneClickLeads") or 0,
                    "conversions": row.get("externalWebsiteConversions") or 0,
                }
        return out


def check_linkedin():
    token = linkedin_token()
    if not token:
        return None
    li = LinkedIn(token)
    budget = Section(":money_with_wings: Out of budget")
    near = Section(":warning: Almost out of budget (90%+ of total spent)")
    ended = Section(":checkered_flag: Ended / end date reached")
    soon = Section(":hourglass_flowing_sand: Ending in the next 7 days")
    billing = Section(":no_entry: Billing or account hold")
    week = {"spend": {}, "impressions": 0, "clicks": 0, "leads": 0, "running": 0}

    for acct in li.accounts():
        aid, aname, cur = acct["id"], acct.get("name") or acct["id"], acct.get("currency", "USD")
        recent = li.analytics(TODAY - dt.timedelta(days=RECENT_DAYS), account_id=aid)
        if not recent:
            continue  # nothing spent in 30 days: nothing to decide on
        last_week = li.analytics(WEEK_START, TODAY - dt.timedelta(days=1), account_id=aid)
        for m in last_week.values():
            week["spend"][cur] = week["spend"].get(cur, 0) + m["spend"]
            week["impressions"] += m["impressions"]
            week["clicks"] += m["clicks"]
            week["leads"] += m["leads"]

        camps = [c for c in li.campaigns(aid) if c["id"] in recent]
        with_budget = [c["id"] for c in camps if c.get("status") == "ACTIVE" and c.get("totalBudget")]
        lifetime = li.analytics(dt.date(2015, 1, 1), campaign_ids=with_budget) if with_budget else {}
        acct_billing = "BILLING_HOLD" in (acct.get("servingStatuses") or [])

        for c in camps:
            cid, status = c["id"], c.get("status")
            serving = set(c.get("servingStatuses") or [])
            sched = c.get("runSchedule") or {}
            end = ms_to_date(sched.get("end"))
            url = f"https://www.linkedin.com/campaignmanager/accounts/{aid}/campaigns/{cid}/details"
            wk = last_week.get(cid, {})
            stats = (f"{money(wk.get('spend', 0), cur)} spent last week, "
                     f"{plural(wk.get('clicks'), 'click')}, {plural(wk.get('leads'), 'lead')}")
            label = f"{link(url, c['name'])} — {esc(aname)}"

            if status == "COMPLETED":
                modified = ms_to_date(((c.get("changeAuditStamps") or {}).get("lastModified") or {}).get("time"))
                when = end or modified
                if when and WEEK_START <= when <= TODAY:
                    ended.add(f"{label} — ended {fmt_date(when)} · {stats}")
                continue

            # ACTIVE from here on
            total = float((c.get("totalBudget") or {}).get("amount") or 0)
            spent = lifetime.get(cid, {}).get("spend", 0)
            budget_note = f" ({money(spent, cur)} of {money(total, cur)})" if total else ""
            holds = sorted(s for s in serving if s.endswith("_HOLD"))
            if any("BUDGET_HOLD" in s for s in holds):
                level = ("account" if "ACCOUNT_TOTAL_BUDGET_HOLD" in serving else
                         "campaign group" if any(s.startswith("CAMPAIGN_GROUP") and "BUDGET" in s for s in serving)
                         else "campaign")
                budget.add(f"{label} — {level} budget used up{budget_note} · {stats}")
            elif any("END_DATE_HOLD" in s for s in holds):
                which = ("campaign group end date" if any(s.startswith("CAMPAIGN_GROUP") for s in holds)
                         else f"end date ({fmt_date(end)})")
                ended.add(f"{label} — {which} reached · {stats}")
            elif acct_billing or "BILLING_HOLD" in serving or "ACCOUNT_SERVING_HOLD" in serving:
                billing.add(f"{label} — {', '.join(holds) or 'BILLING_HOLD on account'}")
            elif "RUNNABLE" in serving:
                week["running"] += 1
                if end and TODAY <= end <= TODAY + dt.timedelta(days=WINDOW_DAYS):
                    soon.add(f"{label} — ends {fmt_date(end)} · {stats}")
                elif total and spent >= BUDGET_WARN * total:
                    near.add(f"{label} — {money(spent, cur)} of {money(total, cur)} · {stats}")

    spend = " + ".join(money(v, k) for k, v in week["spend"].items()) or "$0"
    summary = (f"Last 7 days: {spend} spent · {num(week['impressions'])} impressions · "
               f"{num(week['clicks'])} clicks · {num(week['leads'])} leads · "
               f"{plural(week['running'], 'campaign')} still running")
    return [budget, ended, billing, near, soon], summary


# --------------------------------------------------------------------------- Woodpecker

def woodpecker_accounts(keys):
    """Yield (label, headers, state prefix) for every account to check.

    An agency HQ key reaches every active client account through the x-company-id
    header, so one key covers them all. Any other key covers its own account.
    """
    for label, key in keys:
        hdr = {"x-api-key": key}
        companies, page = [], 1
        try:
            while True:
                res = http("GET", f"{WOODPECKER_API}/v2/agency/companies?active=true&page={page}", hdr) or {}
                companies += res.get("content") or []
                pages = (res.get("pagination_data") or {}).get("total_pages") or 1
                if page >= pages:
                    break
                page += 1
        except RuntimeError:
            companies = []  # not an agency HQ key: a single account
        yield (label or "HQ" if companies else label), hdr, f"{label}:"
        for co in companies:
            yield co.get("name") or str(co["id"]), {**hdr, "x-company-id": str(co["id"])}, f"{label}:{co['id']}:"


def check_woodpecker(state, new_state):
    keys = keys_from_env("WOODPECKER_API_KEY")
    if not keys:
        return None
    first_run = not state.get("woodpecker")
    done = Section(":white_check_mark: Completed")
    empty = Section(":inbox_tray: Running but out of prospects (nothing left in queue)")
    paused = Section(":double_vertical_bar: Paused / stopped")
    failed = Section(":x: Couldn't check these accounts")
    totals = {"sent": 0, "replied": 0, "interested": 0, "running": 0, "accounts": 0}
    old = state.get("woodpecker", {})
    new_state["woodpecker"] = {}

    for label, hdr, prefix in woodpecker_accounts(keys):
        try:
            check_woodpecker_account(label, hdr, prefix, old, new_state["woodpecker"], first_run,
                                     done, empty, paused, totals)
            totals["accounts"] += 1
        except Exception as e:  # one client failing shouldn't hide the other 70
            failed.add(f"{esc(label or 'Woodpecker')}: {esc(str(e)[:150])}")
            print(f"Woodpecker {label}: {e}", file=sys.stderr)
            # keep last week's state for this account so nothing looks "new" next week
            new_state["woodpecker"].update({k: v for k, v in old.items()
                                            if k.startswith(prefix) and k[len(prefix):].isdigit()})

    accounts = f" across {plural(totals['accounts'], 'account')}" if totals["accounts"] > 1 else ""
    if first_run:
        summary = (f"{plural(totals['running'], 'campaign')} running{accounts} "
                   "(weekly sent/reply numbers start next week)")
    else:
        summary = (f"Last 7 days: {plural(totals['sent'], 'email')} sent · "
                   f"{plural(totals['replied'], 'reply', 'replies')} · {num(totals['interested'])} interested · "
                   f"{plural(totals['running'], 'campaign')} running{accounts}")
    return [failed, done, empty, paused], summary


def check_woodpecker_account(label, hdr, prefix, state_wp, new_wp, first_run, done, empty, paused, totals):
    res = http("GET", f"{WOODPECKER_API}/v1/campaign_list?status=RUNNING,PAUSED,STOPPED,COMPLETED", hdr)
    if isinstance(res, dict):  # v1 returns an object on errors
        raise RuntimeError(str(res))
    for c in res or []:
        ref = f"{prefix}{c['id']}"
        prev = state_wp.get(ref, {})
        status = c.get("status")
        changed = prev.get("status") != status
        entry = {"status": status, **{k: prev.get(k) for k in ("sent", "replied", "interested")}}
        new_wp[ref] = entry

        if status == "COMPLETED" and not changed:
            continue
        if status == "COMPLETED" and first_run:
            done.older += 1  # no completion date in the API: count it, list newly completed ones from next week
            done.older_note = "completed before this check started (new ones are listed from next week)"
            continue

        detail = http("GET", f"{WOODPECKER_API}/v1/campaign_list?id={c['id']}", hdr) or []
        st = (detail[0] if isinstance(detail, list) and detail else {}).get("stats") or {}
        for k in ("sent", "replied", "interested"):
            entry[k] = st.get(k, 0)
        delta = {k: st.get(k, 0) - prev[k] if prev.get(k) is not None else None
                 for k in ("sent", "replied", "interested")}
        name = esc(c.get("name") or c["id"]) + (f" ({esc(label)})" if label else "")
        lifetime = (f"{plural(st.get('prospects'), 'prospect')} · {num(st.get('sent'))} sent · "
                    f"{plural(st.get('replied'), 'reply', 'replies')} · {num(st.get('interested'))} interested")

        if status == "RUNNING":
            totals["running"] += 1
            for k in ("sent", "replied", "interested"):
                totals[k] += delta[k] or 0
            if st and st.get("prospects") and not st.get("queue"):
                empty.add(f"{name} — {lifetime}")
        elif status == "COMPLETED":
            done.add(f"{name} — {lifetime}")
        else:  # PAUSED / STOPPED
            if not changed and not delta["sent"]:
                paused.older += 1
                continue
            why = status.lower()
            if status == "PAUSED":
                try:
                    v2 = http("GET", f"{WOODPECKER_API}/v2/campaigns/{c['id']}", hdr) or {}
                    if v2.get("bounce_shield_autopaused_at"):
                        why = "auto-paused by Bounce Shield (high bounce rate)"
                except RuntimeError:
                    pass
            paused.add(f"{name} — {why} · {lifetime}")


# --------------------------------------------------------------------------- Instantly

INSTANTLY_STATUS = {0: "draft", 1: "active", 2: "paused", 3: "completed", 4: "running subsequences",
                    -99: "account suspended", -1: "mailboxes unhealthy", -2: "bounce protect"}


def check_instantly(state, new_state):
    keys = keys_from_env("INSTANTLY_API_KEY")
    if not keys:
        return None
    first_run = not state.get("instantly")
    done = Section(":white_check_mark: Completed")
    empty = Section(":inbox_tray: Active but every lead contacted (follow-ups only)")
    paused = Section(":double_vertical_bar: Paused")
    blocked = Section(":rotating_light: Blocked (suspended account, unhealthy mailboxes, bounce protect)")
    totals = {"sent": 0, "replies": 0, "running": 0}
    new_state["instantly"] = {}

    for label, key in keys:
        hdr = {"Authorization": f"Bearer {key}"}
        lifetime = http("GET", f"{INSTANTLY_API}/campaigns/analytics", hdr) or []
        q = urllib.parse.urlencode({"start_date": WEEK_START.isoformat(), "end_date": TODAY.isoformat(),
                                    "exclude_total_leads_count": "true"})
        weekly = {w["campaign_id"]: w for w in http("GET", f"{INSTANTLY_API}/campaigns/analytics?{q}", hdr) or []}

        for c in lifetime:
            cid, status = c["campaign_id"], c.get("campaign_status")
            ref = f"{label}:{cid}"
            prev = state.get("instantly", {}).get(ref, {})
            changed = prev.get("status") != status
            new_state["instantly"][ref] = {"status": status}
            wk = weekly.get(cid, {})
            sent_wk = wk.get("emails_sent_count") or 0
            # New this week = status changed since last run, or (first run) it still sent emails this week.
            fresh = (changed and not first_run) or sent_wk > 0

            url = f"https://app.instantly.ai/app/campaign/{cid}/analytics"
            name = link(url, c.get("campaign_name") or cid) + (f" ({esc(label)})" if label else "")
            leads = c.get("leads_count") or 0
            line = (f"{name} — {plural(leads, 'lead')} · {num(c.get('emails_sent_count'))} sent · "
                    f"{plural(c.get('reply_count_unique') or c.get('reply_count'), 'reply', 'replies')} · "
                    f"{num(sent_wk)} sent last week")

            if status in (1, 4):
                totals["running"] += 1
                totals["sent"] += sent_wk
                totals["replies"] += wk.get("reply_count_unique") or wk.get("reply_count") or 0
                if leads and (c.get("contacted_count") or 0) >= leads:
                    empty.add(line)
            elif status == 3:
                (done.add(line) if fresh else setattr(done, "older", done.older + 1))
            elif status == 2:
                (paused.add(line) if fresh else setattr(paused, "older", paused.older + 1))
            elif status in (-99, -1, -2):
                blocked.add(f"{line} · *{INSTANTLY_STATUS[status]}*")

    summary = (f"Last 7 days: {plural(totals['sent'], 'email')} sent · "
               f"{plural(totals['replies'], 'reply', 'replies')} · {plural(totals['running'], 'campaign')} running")
    return [blocked, done, empty, paused], summary


# --------------------------------------------------------------------------- Slack

def build_blocks(results):
    header = f"Weekly campaign check · {fmt_date(WEEK_START)} – {fmt_date(TODAY - dt.timedelta(days=1))}"
    blocks = [{"type": "header", "text": {"type": "plain_text", "text": header}}]
    mention = os.environ.get("SLACK_MENTION", "").strip()
    intro = "Campaigns below finished, ran out of budget or stopped. Time to decide: extend, relaunch, or archive."
    blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": f"{mention} {intro}".strip()}})
    flagged = 0
    for name, res in results:
        blocks.append({"type": "divider"})
        if isinstance(res, Exception):
            text = f"*{name}*\n:x: Couldn't check: {esc(res)}"
        elif res is None:
            text = f"*{name}*\n_Not configured (no API credentials), skipped._"
        else:
            sections, summary = res
            lines = [l for s in sections for l in s.render()]
            for sec in sections:  # untruncated copy for the Actions log
                for l in sec.lines:
                    print(f"[{name}] {sec.title}: {l}")
            flagged += sum(len(s.lines) for s in sections)
            body = "\n".join(lines) if lines else ":white_check_mark: Nothing needs a decision this week."
            text = f"*{name}*\n_{esc(summary)}_\n{body}"
        # Slack caps a section's text at 3000 characters.
        chunk = ""
        for line in text.split("\n"):
            if len(chunk) + len(line) + 1 > 2900:
                blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": chunk}})
                chunk = ""
            chunk += line + "\n"
        blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": chunk}})
    return header, flagged, blocks[:50]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true", help="print the Slack message instead of posting it")
    ap.add_argument("--state", help="JSON file with last week's statuses (read, then rewritten)")
    args = ap.parse_args()

    webhook = os.environ.get("SLACK_WEBHOOK_URL")
    if not webhook and not args.dry_run:
        sys.exit("Missing environment variable SLACK_WEBHOOK_URL")

    state = {}
    if args.state and os.path.exists(args.state):
        with open(args.state) as f:
            state = json.load(f)
    new_state = {k: v for k, v in state.items()}

    results = []
    for name, key, fn in (("LinkedIn Ads", None, check_linkedin),
                          ("Woodpecker", "woodpecker", lambda: check_woodpecker(state, new_state)),
                          ("Instantly", "instantly", lambda: check_instantly(state, new_state))):
        try:
            results.append((name, fn()))
        except Exception as e:  # report it in Slack, keep the other sources
            print(f"{name} failed: {e}", file=sys.stderr)
            results.append((name, e))
            if key and key in state:
                new_state[key] = state[key]  # keep last week's state for the next run
            elif key:
                new_state.pop(key, None)

    header, flagged, blocks = build_blocks(results)
    fallback = f"{header}: {flagged} campaigns need a decision"
    if args.dry_run:
        print(fallback + "\n")
        for b in blocks:
            if b["type"] == "section":
                print(b["text"]["text"])
            elif b["type"] == "divider":
                print("-" * 60)
    else:
        res = http("POST", webhook, body={"text": fallback, "blocks": blocks})
        print(f"Posted to Slack ({res}): {fallback}")

    if args.state:
        new_state["last_run"] = NOW.isoformat()
        with open(args.state, "w") as f:
            json.dump(new_state, f, indent=1)

    sys.exit(1 if any(isinstance(r, Exception) for _, r in results) else 0)


if __name__ == "__main__":
    main()
