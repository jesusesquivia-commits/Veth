#!/usr/bin/env python3
"""Build an email audience from GetLeads and save it as CSV.

Usage:
  GETLEADS_API_KEY=... python scripts/getleads_audience.py audiences/saterman_hr_leaders_us.json
  add --count to print the audience size only (free, no export)

The JSON file holds the GetLeads contact-search "filters" plus an output name.
Writes two files under output/:
  <name>_all.csv         every contact with a work email (GetLeads email_status kept)
  <name>_send_ready.csv  only rows GetLeads marks VALID, deduplicated by email
"""
import csv
import io
import json
import os
import sys
import time
import urllib.error
import urllib.request

BASE = "https://app.getleads.io/api/v1"
COLUMNS = [
    "first_name", "last_name", "full_name", "work_email", "email_status",
    "current_title", "company_name", "company_domain", "main_industry",
    "company_industry", "linkedin_employee_count_exact", "contact_city",
    "contact_state", "contact_country", "linkedin_url", "company_linkedin_url",
]


def api(method, path, body=None):
    key = os.environ["GETLEADS_API_KEY"]
    data = json.dumps(body).encode() if body is not None else None
    for attempt in range(5):
        req = urllib.request.Request(
            BASE + path, data=data, method=method,
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 429:
                time.sleep(int(e.headers.get("Retry-After", "10")))
                continue
            sys.exit(f"GetLeads {method} {path} -> {e.code}: {e.read().decode()[:500]}")
    sys.exit("GetLeads rate limit: gave up after retries")


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not args:
        sys.exit(__doc__)
    spec = json.load(open(args[0]))
    filters = dict(spec["filters"], require_email=True)
    name = spec["name"]

    count = api("POST", "/contacts/search/count", {"filters": filters})
    print(f"Matching contacts with a work email: {count['total_matching']}")
    if "--count" in sys.argv:
        return
    if count.get("code") == "fair_use_limit" or count.get("exportable_rows") == 0:
        usage = api("GET", "/usage/fair-use")
        sys.exit(f"Export blocked: {count.get('message')} Daily limit resets at {usage['daily']['resets_at']}.")

    job = api("POST", "/contacts/search/export",
              {"filters": filters, "columns": COLUMNS, "max_rows": 50000})
    export_id = job["export_id"]
    print(f"Export started: {export_id}")
    while True:
        time.sleep(5)
        st = api("GET", f"/contacts/search/export/{export_id}")
        if st.get("job_status") == "completed":
            break
        if st.get("job_status") == "failed":
            sys.exit(f"Export failed: {st}")
    with urllib.request.urlopen(st["export_url"], timeout=300) as r:
        rows = list(csv.DictReader(io.StringIO(r.read().decode("utf-8-sig"))))

    def get(row, *keys):
        for k in keys:
            if row.get(k):
                return row[k].strip()
        return ""

    out_dir = os.path.join(os.path.dirname(__file__), "..", "output")
    os.makedirs(out_dir, exist_ok=True)
    all_path = os.path.join(out_dir, f"{name}_all.csv")
    ready_path = os.path.join(out_dir, f"{name}_send_ready.csv")
    with open(all_path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=rows[0].keys() if rows else COLUMNS)
        w.writeheader()
        w.writerows(rows)

    seen, ready = set(), []
    for row in rows:
        email = get(row, "Work Email", "work_email").lower()
        status = get(row, "Email Status", "email_status").upper()
        if not email or status != "VALID" or email in seen:
            continue
        seen.add(email)
        ready.append(row)
    with open(ready_path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=rows[0].keys() if rows else COLUMNS)
        w.writeheader()
        w.writerows(ready)

    print(f"Exported {len(rows)} rows -> {all_path}")
    print(f"Send-ready (VALID, deduplicated): {len(ready)} -> {ready_path}")


if __name__ == "__main__":
    main()
