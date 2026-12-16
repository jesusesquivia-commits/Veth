#!/usr/bin/env python3
"""Pull LinkedIn Ads results for every ad account the token can see, by ISO week and campaign.

Writes dashboards/linkedin/linkedin_accounts.json, one row for every ad account the token's user has a role on
(status, role, currency; accounts LinkedIn no longer finds are listed as NOT_FOUND), and
dashboards/linkedin/linkedin_weekly.json as {rows, meta}; one row per account x campaign x ISO week
(Mon-Sun) with impressions, clicks, landing-page clicks, spend in USD, lead-form opens, lead-form leads and
website conversions, for the last 13 full weeks plus the current week. Rows with no impressions are left out.

Auth: the LinkedIn access token is a network secret on the cloud environment; the proxy adds the
Authorization header to requests for api.linkedin.com, so this script sends none of its own.
Outside that environment set LINKEDIN_TOKEN and it is sent as a Bearer token.

Usage: python scripts/dashboards/linkedin_weekly.py [--weeks 13] [--out dashboards/linkedin/linkedin_weekly.json]
"""
import argparse, datetime as dt, json, os, sys, time, urllib.error, urllib.parse, urllib.request

BASE = "https://api.linkedin.com/rest"
VERSION = os.environ.get("LINKEDIN_API_VERSION", "202611")
FIELDS = "impressions,clicks,landingPageClicks,costInUsd,oneClickLeadFormOpens,oneClickLeads,externalWebsiteConversions,dateRange,pivotValues"


def get(path, query, retries=4):
    url = f"{BASE}/{path}?{query}"
    headers = {"LinkedIn-Version": VERSION, "X-Restli-Protocol-Version": "2.0.0", "Accept": "application/json",
               "User-Agent": "veth-leadgen-dashboard/1.0"}
    if os.environ.get("LINKEDIN_TOKEN"):
        headers["Authorization"] = f"Bearer {os.environ['LINKEDIN_TOKEN']}"
    for attempt in range(retries + 1):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=60) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 504) and attempt < retries:
                time.sleep(2 ** (attempt + 1)); continue
            raise RuntimeError(f"GET {path} -> HTTP {e.code}: {e.read()[:300]!r}") from None


def paged(path, query):
    token = None
    while True:
        q = query + (f"&pageToken={urllib.parse.quote(token)}" if token else "")
        d = get(path, q)
        yield from d.get("elements", [])
        token = (d.get("metadata") or {}).get("nextPageToken")
        if not token:
            break


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--weeks", type=int, default=13, help="full weeks before the current one")
    ap.add_argument("--out", default="dashboards/linkedin/linkedin_weekly.json")
    ap.add_argument("--accounts-out", default="dashboards/linkedin/linkedin_accounts.json")
    args = ap.parse_args()

    today = dt.date.today()
    start = today - dt.timedelta(days=today.weekday()) - dt.timedelta(weeks=args.weeks)
    rng = f"(start:(year:{start.year},month:{start.month},day:{start.day}),end:(year:{today.year},month:{today.month},day:{today.day}))"

    statuses = "List(ACTIVE,DRAFT,CANCELED,PENDING_DELETION,REMOVED)"
    accounts = list(paged("adAccounts", f"q=search&search=(status:(values:{statuses}))&pageSize=100"))
    roles = {u["account"].split(":")[-1]: u.get("role") for u in paged("adAccountUsers", "q=authenticatedUser&count=100")}
    rows, errors = {}, []
    for a in accounts:
        urn = f"urn:li:sponsoredAccount:{a['id']}"
        try:
            stats = get("adAnalytics", f"q=analytics&pivot=CAMPAIGN&timeGranularity=DAILY&dateRange={rng}"
                                       f"&accounts=List({urllib.parse.quote(urn)})&fields={FIELDS}").get("elements", [])
            if not stats:
                continue
            names = {f"urn:li:sponsoredCampaign:{c['id']}": c.get("name", str(c["id"]))
                     for c in paged(f"adAccounts/{a['id']}/adCampaigns", "q=search&pageSize=100")}
            for s in stats:
                d = s["dateRange"]["start"]
                y, w, _ = dt.date(d["year"], d["month"], d["day"]).isocalendar()
                camp = s["pivotValues"][0]
                key = (f"{y}|{w:02d}", str(a["id"]), names.get(camp, camp))
                r = rows.setdefault(key, {"week": key[0], "account_id": key[1], "account": a["name"], "campaign": key[2], "impressions": 0, "clicks": 0,
                                          "landing_page_clicks": 0, "spend_usd": 0.0, "form_opens": 0, "leads": 0, "conversions": 0})
                r["impressions"] += s.get("impressions", 0); r["clicks"] += s.get("clicks", 0)
                r["landing_page_clicks"] += s.get("landingPageClicks", 0); r["spend_usd"] += float(s.get("costInUsd", 0) or 0)
                r["form_opens"] += s.get("oneClickLeadFormOpens", 0); r["leads"] += s.get("oneClickLeads", 0)
                r["conversions"] += s.get("externalWebsiteConversions", 0)
        except Exception as e:  # keep the other accounts
            errors.append(f"{a['name']}: {str(e)[:200]}")
        time.sleep(0.2)

    found = {str(a["id"]) for a in accounts}
    acct_rows = [{"account_id": str(a["id"]), "account": a["name"], "status": a.get("status"), "test": bool(a.get("test")),
                  "currency": a.get("currency"), "role": roles.get(str(a["id"]))} for a in accounts]
    acct_rows += [{"account_id": i, "account": f"Account {i}", "status": "NOT_FOUND", "test": False, "currency": None, "role": r}
                  for i, r in roles.items() if i not in found]
    out = [dict(r, spend_usd=round(r["spend_usd"], 2)) for r in sorted(rows.values(), key=lambda r: (r["week"], r["account"], r["campaign"])) if r["impressions"] > 0]
    meta = [{"label": "linkedin_weekly.py", "value": open(__file__).read(), "type": "code", "lang": "python"},
            {"label": "Input", "value": f"LinkedIn Marketing API (version {VERSION}) adAnalytics by campaign and day, {start} to {today}, {len(accounts)} ad accounts"},
            {"label": "Pulled at", "value": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}]
    if errors:
        meta.append({"label": "Accounts that failed", "value": "\n".join(errors)})
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    json.dump({"rows": out, "meta": meta}, open(args.out, "w"))
    json.dump({"rows": sorted(acct_rows, key=lambda r: r["account"].lower()), "meta": meta[:3]}, open(args.accounts_out, "w"))
    print(f"{len(acct_rows)} accounts listed -> {args.accounts_out}")
    print(f"{len(accounts)} accounts, {len(out)} rows, {len(errors)} errors -> {args.out}")
    for e in errors:
        print("  ", e, file=sys.stderr)


if __name__ == "__main__":
    main()
