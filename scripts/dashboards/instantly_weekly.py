#!/usr/bin/env python3
"""Pull Instantly cold-email results for every client workspace into one JSON file.

Reads every environment variable named INSTANTLY_KEY_<ACCOUNT> (one Instantly API v2 key per
client workspace) and writes, per workspace, the same shape woodpecker_weekly.py writes, so
build_email_files.py can merge both:
  - per ISO week: replies, positive / maybe-later / negative replies, and emails sent
      replies     Instantly's own count of human replies (unique_replies in /campaigns/analytics/daily,
                  which leaves out automatic replies), summed by week; never less than interested +
                  not_interested for that week
      interested  replied leads (filter FILTER_VAL_REPLIED), dated by their last reply, with interest status Interested, Meeting booked, Meeting completed or Won (1-4)
      not_interested  Not interested, Wrong person or Lost (-1 to -3)
      maybe_later Instantly has no such status, so always 0
      sent        emails sent per day from /campaigns/analytics/daily, summed by week (actual counts)
  - lifetime stats of every active campaign and every campaign created in the window
  - campaign status counts

Usage: python scripts/dashboards/instantly_weekly.py [--weeks 12] [--out data/instantly_weekly.json]
"""
import argparse, concurrent.futures as cf, datetime as dt, json, os, sys, time
import urllib.error, urllib.parse, urllib.request

BASE = "https://api.instantly.ai/api/v2"
UA = "veth-leadgen-dashboard/1.0"
# Instantly campaign status codes -> the status names the dashboard uses (Woodpecker's)
STATUS = {0: "DRAFT", 1: "RUNNING", 2: "PAUSED", 3: "COMPLETED", 4: "RUNNING",
          -1: "ACCOUNTS_UNHEALTHY", -2: "BOUNCE_PROTECT", -99: "SUSPENDED"}
POSITIVE, NEGATIVE, OUT_OF_OFFICE = {1, 2, 3, 4}, {-1, -2, -3}, 0


def call(key, path, params=None, body=None, retries=4):
    url = f"{BASE}/{path}" + (f"?{urllib.parse.urlencode(params)}" if params else "")
    data = json.dumps(body).encode() if body is not None else None
    for attempt in range(retries + 1):
        req = urllib.request.Request(url, data=data, method="POST" if data else "GET", headers={
            "Authorization": f"Bearer {key}", "Accept": "application/json", "User-Agent": UA,
            **({"Content-Type": "application/json"} if data else {})})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.loads(r.read() or b"null")
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 504) and attempt < retries:
                time.sleep(2 ** (attempt + 2)); continue
            msg = e.read()[:200].decode("utf-8", "replace")
            raise RuntimeError(f"{path} -> HTTP {e.code}: {msg}") from None
        except (urllib.error.URLError, TimeoutError):
            if attempt < retries:
                time.sleep(2 ** (attempt + 2)); continue
            raise


def paged(key, path, body=None, params=None):
    out, after = [], None
    while True:
        if body is not None:
            d = call(key, path, body={**body, "limit": 100, **({"starting_after": after} if after else {})})
        else:
            d = call(key, path, params={**(params or {}), "limit": 100, **({"starting_after": after} if after else {})})
        out += d.get("items") or []
        after = d.get("next_starting_after")
        if not after or not d.get("items"):
            return out


def parse_ts(s):
    try:
        return dt.datetime.fromisoformat(s.replace("Z", "+00:00")) if s else None
    except ValueError:
        return None


def week_key(d):
    y, w, _ = d.isocalendar()
    return f"{y}-W{w:02d}"


def empty_week():
    return {"replies": 0, "interested": 0, "maybe_later": 0, "not_interested": 0, "sent": 0}


def pull_account(name, key, since, today):
    acc = {"account": name, "weekly": {}, "campaigns": [], "status_counts": {}, "error": None}
    try:
        for p in paged(key, "leads/list", body={"filter": "FILTER_VAL_REPLIED"}):
            status = p.get("lt_interest_status")
            d = parse_ts(p.get("timestamp_last_reply")) or parse_ts(p.get("timestamp_last_interest_change"))
            if status == OUT_OF_OFFICE or not d or d.date() < since:
                continue
            w = acc["weekly"].setdefault(week_key(d), empty_week())
            if status in POSITIVE:
                w["interested"] += 1
            elif status in NEGATIVE:
                w["not_interested"] += 1

        daily = call(key, "campaigns/analytics/daily", {"start_date": since.isoformat(), "end_date": today.isoformat()}) or []
        for day in daily:
            d = dt.date.fromisoformat(day["date"])
            w = acc["weekly"].setdefault(week_key(d), empty_week())
            w["sent"] += day.get("sent") or 0
            w["replies"] += day.get("unique_replies") or 0
        for w in acc["weekly"].values():
            w["replies"] = max(w["replies"], w["interested"] + w["not_interested"])

        camps = paged(key, "campaigns")
        for c in camps:
            s = STATUS.get(c.get("status"), str(c.get("status")))
            acc["status_counts"][s] = acc["status_counts"].get(s, 0) + 1
        stats = {a["campaign_id"]: a for a in (call(key, "campaigns/analytics") or [])}
        for c in camps:
            status = STATUS.get(c.get("status"), str(c.get("status")))
            created = parse_ts(c.get("timestamp_created"))
            if status == "DRAFT" or not (status == "RUNNING" or (created and created.date() >= since)):
                continue
            a = stats.get(c["id"]) or {}
            sent, bounced = a.get("emails_sent_count") or 0, a.get("bounced_count") or 0
            seqs = c.get("sequences") or [{}]
            acc["campaigns"].append({
                "id": c["id"], "name": c.get("name"), "status": status,
                "created": created.date().isoformat() if created else "",
                "prospects": a.get("leads_count") or 0, "sent": sent, "delivery": max(0, sent - bounced),
                "bounced": bounced, "replied": a.get("reply_count_unique") or 0,
                "interested": a.get("total_opportunities") or 0, "maybe_later": 0, "not_interested": 0,
                "optout": a.get("unsubscribed_count") or 0,
                "queue": max(0, (a.get("leads_count") or 0) - (a.get("contacted_count") or 0)),
                "steps": len(seqs[0].get("steps") or []),
            })
    except Exception as e:  # keep the other workspaces
        acc["error"] = str(e)[:300]
    return acc


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--weeks", type=int, default=12)
    ap.add_argument("--out", default="data/instantly_weekly.json")
    ap.add_argument("--only", help="comma-separated account names to pull (debug)")
    args = ap.parse_args()

    keys = {k[len("INSTANTLY_KEY_"):]: v for k, v in os.environ.items() if k.startswith("INSTANTLY_KEY_") and v}
    if args.only:
        keys = {k: v for k, v in keys.items() if k in args.only.split(",")}
    if not keys:
        sys.exit("No INSTANTLY_KEY_* environment variables set")
    today = dt.date.today()
    since = today - dt.timedelta(days=today.weekday()) - dt.timedelta(weeks=args.weeks - 1)

    with cf.ThreadPoolExecutor(max_workers=4) as ex:
        accounts = list(ex.map(lambda kv: pull_account(kv[0], kv[1], since, today), sorted(keys.items())))
    for a in accounts:
        print(f"{a['account']:<28} campaigns={len(a['campaigns']):<4} weeks={len(a['weekly']):<3} {'ERROR ' + a['error'] if a['error'] else ''}")

    os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
    out = {"generated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "since": since.isoformat(), "accounts": accounts}
    with open(args.out, "w") as f:
        json.dump(out, f, indent=1)
    print(f"wrote {args.out} ({len(accounts)} accounts)")


if __name__ == "__main__":
    main()
