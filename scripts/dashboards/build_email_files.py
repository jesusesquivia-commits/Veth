#!/usr/bin/env python3
"""Turn data/email_weekly.json (+ snapshots) into the three files the email dashboard reads.

  dashboards/email/email_weekly.json     one row per account x ISO week: replies, positive, maybe later, negative,
                                         and emails sent that week when two weekly snapshots exist
  dashboards/email/email_campaigns.json  one row per running or recently created campaign (lifetime stats)
  dashboards/email/email_accounts.json   one row per Woodpecker account: pull status and campaign counts

Each file is {rows, meta}; meta carries this script's own code so readers can check how rows were made.
Usage: python scripts/dashboards/build_email_files.py
"""
import datetime as dt, json, os

SRC = "data/email_weekly.json"
SNAP = "data/woodpecker_snapshots.jsonl"
OUT = "dashboards/email"


def iso_week(d):
    y, w, _ = d.isocalendar()
    return f"{y}-W{w:02d}"


def main():
    src = json.load(open(SRC))
    code = open(__file__).read()
    meta = [{"label": "build_email_files.py", "value": code, "type": "code", "lang": "python"},
            {"label": "Input", "value": f"{SRC} pulled {src['generated']} from the Woodpecker API (scripts/dashboards/woodpecker_weekly.py)"}]

    # Weekly sends from snapshots: sent(snapshot at end of week) - sent(snapshot a week earlier), per account.
    snaps = []
    if os.path.exists(SNAP):
        for line in open(SNAP):
            if line.strip():
                snaps.append(json.loads(line))
    by_week = {}
    for s in snaps:  # keep the latest snapshot of each ISO week
        by_week[iso_week(dt.date.fromisoformat(s["date"]))] = s
    weeks_sorted = sorted(by_week)
    sent = {}
    for a, b in zip(weeks_sorted, weeks_sorted[1:]):
        for acc, v in by_week[b]["accounts"].items():
            prev = by_week[a]["accounts"].get(acc)
            if prev is not None:
                sent[(acc, b)] = max(0, v["sent"] - prev["sent"])

    weekly, campaigns, accounts = [], [], []
    for a in src["accounts"]:
        acc = a["account"]
        accounts.append({"account": acc, "status": "error" if a["error"] else "ok",
                         "error": (a["error"] or "")[:160],
                         "running_campaigns": a["status_counts"].get("RUNNING", 0),
                         "total_campaigns": sum(a["status_counts"].values())})
        for wk, v in sorted(a["weekly"].items()):
            weekly.append({"account": acc, "week": wk, **v, "sent": sent.get((acc, wk))})
        for c in a["campaigns"]:
            if not c["sent"]:
                continue
            created = dt.date.fromisoformat(c["created"]) if c["created"] else None
            campaigns.append({"key": f"{acc} · {c['id']}", "account": acc, "id": c["id"], "campaign": c["name"],
                              "status": c["status"], "created": c["created"],
                              "created_week": iso_week(created) if created else None,
                              **{k: c[k] for k in ("prospects", "sent", "delivery", "bounced", "replied", "interested",
                                                   "maybe_later", "not_interested", "optout", "queue", "steps")}})
    os.makedirs(OUT, exist_ok=True)
    for name, rows in (("email_weekly", weekly), ("email_campaigns", campaigns), ("email_accounts", accounts)):
        with open(f"{OUT}/{name}.json", "w") as f:
            json.dump({"rows": rows, "meta": meta}, f)
        print(f"{OUT}/{name}.json: {len(rows)} rows")


if __name__ == "__main__":
    main()
