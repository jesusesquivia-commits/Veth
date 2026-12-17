#!/usr/bin/env python3
"""Turn data/email_weekly.json (Woodpecker) and data/instantly_weekly.json (Instantly) into the three
files the email dashboard reads. Every row has a platform; Instantly accounts are labelled "<NAME> (Instantly)"
so a client on both platforms shows as two accounts.

  dashboards/email/email_weekly.json     one row per account x ISO week: replies, positive, maybe later, negative,
                                         and emails sent per week (from the sends state, see below)
  dashboards/email/email_campaigns.json  one row per running or recently created campaign (lifetime stats)
  dashboards/email/email_accounts.json   one row per account on either platform: pull status and campaign counts

Each file is {rows, meta}; meta carries this script's own code so readers can check how rows were made.

Instantly reports emails sent per day, so its weekly sends are exact (see instantly_weekly.py).
Woodpecker only reports lifetime totals, so its weekly sends come from a small state document kept in the
email dashboard's database (refresh/woodpecker): each campaign's lifetime "sent" at the last refresh, plus
the weekly sends worked out so far. This run's sends = growth of every campaign's "sent" since then
(a campaign created since then counts in full), credited to the ISO week before today's date.
--state is that document as read from the dashboard (a db_get file, or empty/missing on the first run);
--state-out is the updated document to write back.

Usage: python scripts/dashboards/build_email_files.py [--state prev.jsonl] [--state-out state.json]
"""
import argparse, datetime as dt, json, os

SRC = "data/email_weekly.json"
INSTANTLY = "data/instantly_weekly.json"
OUT = "dashboards/email"


def iso_week(d):
    y, w, _ = d.isocalendar()
    return f"{y}-W{w:02d}"


def main():
    src = json.load(open(SRC))
    code = open(__file__).read()
    meta = [{"label": "build_email_files.py", "value": code, "type": "code", "lang": "python"},
            {"label": "Input", "value": f"{SRC} pulled {src['generated']} from the Woodpecker API (scripts/dashboards/woodpecker_weekly.py)"}]
    inst = json.load(open(INSTANTLY)) if os.path.exists(INSTANTLY) else {"accounts": []}
    if inst.get("generated"):
        meta.append({"label": "Input", "value": f"{INSTANTLY} pulled {inst['generated']} from the Instantly API v2 (scripts/dashboards/instantly_weekly.py)"})

    ap = argparse.ArgumentParser()
    ap.add_argument("--state", help="previous state (db_get as_file output or plain JSON)")
    ap.add_argument("--state-out", default="dashboards/email/state.json")
    args = ap.parse_args()

    prev = {}
    if args.state and os.path.exists(args.state):
        # Accepts compact or pretty-printed JSON, optionally preceded by non-JSON lines.
        txt = open(args.state).read()
        start = txt.find("{")
        if start >= 0:
            d, _ = json.JSONDecoder().raw_decode(txt[start:])
            prev = d.get("data", d) if "campaigns" not in d else d
    pulled = dt.datetime.fromisoformat(src["generated"])
    prev_campaigns = prev.get("campaigns") or {}
    prev_pulled = dt.datetime.fromisoformat(prev["pulled_at"]) if prev.get("pulled_at") else None
    sent_by_week = prev.get("sent_by_week") or {}

    cur_campaigns = {}
    for a in src["accounts"]:
        if a["error"]:
            continue
        for c in a["campaigns"]:
            cur_campaigns[f"{a['account']}|{c['id']}"] = (a["account"], c["sent"], c["created"])
    if prev_pulled and (pulled - prev_pulled).days >= 3:  # one credit per refresh, at least a few days apart
        wk = iso_week((pulled - dt.timedelta(days=1)).date())
        for key, (acc, sent_now, created) in cur_campaigns.items():
            if key in prev_campaigns:
                inc = max(0, sent_now - prev_campaigns[key])
            elif created and dt.date.fromisoformat(created) >= prev_pulled.date():
                inc = sent_now
            else:
                continue  # not seen last time and older: its growth can't be told apart from history
            if inc:
                sent_by_week.setdefault(acc, {})
                sent_by_week[acc][wk] = sent_by_week[acc].get(wk, 0) + inc
        state_campaigns = {k: v[1] for k, v in cur_campaigns.items()}
        state_pulled = src["generated"]
    elif prev_pulled:  # too soon after the last refresh: keep its baseline, credit nothing
        state_campaigns = {**prev_campaigns, **{k: v[1] for k, v in cur_campaigns.items() if k not in prev_campaigns}}
        state_pulled = prev["pulled_at"]
    else:  # first run: this pull becomes the baseline
        state_campaigns = {k: v[1] for k, v in cur_campaigns.items()}
        state_pulled = src["generated"]
    sent = {(acc, wk): n for acc, weeks in sent_by_week.items() for wk, n in weeks.items()}

    weekly, campaigns, accounts = [], [], []
    for a in src["accounts"]:
        a["platform"] = "Woodpecker"
    for a in inst["accounts"]:
        a["platform"] = "Instantly"
        a["account"] = f"{a['account']} (Instantly)"
        sent.update({(a["account"], wk): v["sent"] for wk, v in a["weekly"].items()})
    for a in src["accounts"] + inst["accounts"]:
        acc, plat = a["account"], a["platform"]
        accounts.append({"account": acc, "platform": plat, "status": "error" if a["error"] else "ok",
                         "error": (a["error"] or "")[:160],
                         "running_campaigns": a["status_counts"].get("RUNNING", 0),
                         "total_campaigns": sum(a["status_counts"].values())})
        weeks = set(a["weekly"]) | {wk for (x, wk) in sent if x == acc}
        for wk in sorted(weeks):
            v = a["weekly"].get(wk, {"replies": 0, "interested": 0, "maybe_later": 0, "not_interested": 0})
            v = {k: v.get(k, 0) for k in ("replies", "interested", "maybe_later", "not_interested")}
            weekly.append({"account": acc, "platform": plat, "week": wk, **v, "sent": sent.get((acc, wk))})
        for c in a["campaigns"]:
            if not c["sent"]:
                continue
            created = dt.date.fromisoformat(c["created"]) if c["created"] else None
            campaigns.append({"key": f"{acc} · {c['id']}", "account": acc, "platform": plat, "id": c["id"], "campaign": c["name"],
                              "status": c["status"], "created": c["created"],
                              "created_week": iso_week(created) if created else None,
                              **{k: c[k] for k in ("prospects", "sent", "delivery", "bounced", "replied", "interested",
                                                   "maybe_later", "not_interested", "optout", "queue", "steps")}})
    os.makedirs(OUT, exist_ok=True)
    for name, rows in (("email_weekly", weekly), ("email_campaigns", campaigns), ("email_accounts", accounts)):
        with open(f"{OUT}/{name}.json", "w") as f:
            json.dump({"rows": rows, "meta": meta}, f)
        print(f"{OUT}/{name}.json: {len(rows)} rows")
    with open(args.state_out, "w") as f:
        json.dump({"pulled_at": state_pulled, "campaigns": state_campaigns, "sent_by_week": sent_by_week}, f)
    print(f"{args.state_out}: baseline {state_pulled}, {len(state_campaigns)} Woodpecker campaigns, sends for {len(sent)} account-weeks")


if __name__ == "__main__":
    main()
