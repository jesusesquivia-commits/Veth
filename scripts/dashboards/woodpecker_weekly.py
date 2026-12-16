#!/usr/bin/env python3
"""Pull Woodpecker cold-email results for every client account into one JSON file.

Reads every environment variable named WOODPECKER_KEY_<ACCOUNT> (one Woodpecker
API key per client account) and writes, per account:
  - replies and positive / maybe-later / negative replies bucketed by ISO week
    (date of the prospect's last reply)
  - stats for every RUNNING campaign and every campaign created in the window
    (prospects, sent, delivered, bounced, replied, interested)
  - campaign status counts

Woodpecker's API only gives lifetime campaign totals, so weekly *sends* are
taken from campaign stats grouped by campaign creation week, and each run also
appends a cumulative snapshot to data/woodpecker_snapshots.jsonl so exact
week-over-week deltas build up from the first run onward.

Usage: python scripts/dashboards/woodpecker_weekly.py [--weeks 12] [--out data/email_weekly.json]
"""
import argparse, concurrent.futures as cf, datetime as dt, json, os, sys, time
import urllib.error, urllib.parse, urllib.request

BASE = "https://api.woodpecker.co/rest/v1"
UA = "veth-leadgen-dashboard/1.0"


def get(key, path, params=None, retries=4):
    url = f"{BASE}/{path}" + (f"?{urllib.parse.urlencode(params)}" if params else "")
    for attempt in range(retries + 1):
        req = urllib.request.Request(url, headers={"x-api-key": key, "Accept": "application/json", "User-Agent": UA})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                raw = r.read()
                return json.loads(raw) if raw.strip() else []
        except urllib.error.HTTPError as e:
            if e.code in (409, 429, 500, 502, 503, 504) and attempt < retries:
                time.sleep(2 ** (attempt + 1)); continue
            raise RuntimeError(f"GET {path} -> HTTP {e.code}: {e.read()[:200]!r}") from None
        except (urllib.error.URLError, TimeoutError):
            if attempt < retries:
                time.sleep(2 ** (attempt + 1)); continue
            raise


def prospects(key, **filters):
    page, out, seen = 1, [], set()
    while True:
        batch = get(key, "prospects", {"per_page": 500, "page": page, **filters})
        if isinstance(batch, dict):  # Woodpecker returns an object when there are no results
            if batch.get("status", {}).get("code") not in (None, "E_NO_PROSPECTS", "E_EMPTY"):
                if batch.get("status", {}).get("status") == "ERROR" and "NO" not in batch["status"].get("code", ""):
                    raise RuntimeError(f"prospects {filters}: {batch}")
            break
        for p in batch:
            if p.get("id") not in seen:
                seen.add(p.get("id")); out.append(p)
        if len(batch) < 500:
            break
        page += 1
    return out


def parse_ts(s):
    if not s:
        return None
    try:
        return dt.datetime.strptime(s, "%Y-%m-%dT%H:%M:%S%z")
    except ValueError:
        return None


def week_key(d):
    y, w, _ = d.isocalendar()
    return f"{y}-W{w:02d}"


def pull_account(name, key, since):
    acc = {"account": name, "weekly": {}, "campaigns": [], "status_counts": {}, "error": None}
    try:
        # A reply is any prospect with status REPLIED or a reply category set
        # (prospects marked not interested often move to OPT_OUT / BLACKLIST).
        replied = {p["id"]: p for p in prospects(key, status="REPLIED")}
        categories = {}
        for field, val in (("interested", "INTERESTED"), ("maybe_later", "MAYBE-LATER"), ("not_interested", "NOT-INTERESTED")):
            for p in prospects(key, interested=val):
                replied.setdefault(p["id"], p)
                categories[p["id"]] = field
        for pid, p in replied.items():
            d = parse_ts(p.get("last replied"))
            if not d or d.date() < since:
                continue
            w = acc["weekly"].setdefault(week_key(d), {"replies": 0, "interested": 0, "maybe_later": 0, "not_interested": 0})
            w["replies"] += 1
            if pid in categories:
                w[categories[pid]] += 1

        camps = get(key, "campaign_list")
        camps = camps if isinstance(camps, list) else []
        for c in camps:
            acc["status_counts"][c.get("status")] = acc["status_counts"].get(c.get("status"), 0) + 1
        wanted = [c for c in camps if c.get("status") == "RUNNING"
                  or ((parse_ts(c.get("created")) or dt.datetime.min.replace(tzinfo=dt.timezone.utc)).date() >= since)]
        def detail(c):
            d = get(key, "campaign_list", {"id": c["id"]})
            d = d[0] if isinstance(d, list) and d else {}
            s = d.get("stats") or {}
            return {
                "id": c["id"], "name": c.get("name"), "status": c.get("status"),
                "created": (d.get("created") or c.get("created") or "")[:10],
                **{k: s.get(k, 0) for k in ("prospects", "sent", "delivery", "bounced", "replied", "interested",
                                             "maybe_later", "not_interested", "optout", "queue", "autoreplied")},
                "steps": len(s.get("emails") or []),
            }
        with cf.ThreadPoolExecutor(max_workers=int(os.environ.get("WP_DETAIL_WORKERS", "4"))) as ex:
            acc["campaigns"] = list(ex.map(detail, [c for c in wanted if c.get("status") != "DRAFT"]))
    except Exception as e:  # keep the other accounts
        acc["error"] = str(e)[:300]
    return acc


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--weeks", type=int, default=12)
    ap.add_argument("--out", default="data/email_weekly.json")
    ap.add_argument("--snapshots", default="data/woodpecker_snapshots.jsonl")
    ap.add_argument("--only", help="comma-separated account names to pull (debug)")
    args = ap.parse_args()

    keys = {k[len("WOODPECKER_KEY_"):]: v for k, v in os.environ.items() if k.startswith("WOODPECKER_KEY_") and v}
    if args.only:
        keys = {k: v for k, v in keys.items() if k in args.only.split(",")}
    if not keys:
        sys.exit("No WOODPECKER_KEY_* environment variables set")
    today = dt.date.today()
    since = today - dt.timedelta(days=today.weekday()) - dt.timedelta(weeks=args.weeks - 1)

    with cf.ThreadPoolExecutor(max_workers=8) as ex:
        accounts = list(ex.map(lambda kv: pull_account(kv[0], kv[1], since), sorted(keys.items())))
    for a in accounts:
        print(f"{a['account']:<28} campaigns={len(a['campaigns']):<4} weeks={len(a['weekly']):<3} {'ERROR ' + a['error'] if a['error'] else ''}")

    os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
    out = {"generated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "since": since.isoformat(), "accounts": accounts}
    with open(args.out, "w") as f:
        json.dump(out, f, indent=1)
    snap = {"date": today.isoformat(), "accounts": {a["account"]: {k: sum(c[k] for c in a["campaigns"] if c["status"] == "RUNNING")
            for k in ("sent", "delivery", "bounced", "replied", "interested")} for a in accounts if not a["error"]}}
    with open(args.snapshots, "a") as f:
        f.write(json.dumps(snap) + "\n")
    print(f"wrote {args.out} ({len(accounts)} accounts)")


if __name__ == "__main__":
    main()
