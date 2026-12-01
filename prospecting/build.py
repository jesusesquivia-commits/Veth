"""Merge companies + contacts + emails + live checks into the final CSVs (written to the repo)."""
import json, csv, os, re, datetime
from collections import Counter, defaultdict
REPO = "/home/user/Veth"
TODAY = datetime.date(2026, 12, 1)

def jl(f): return [json.loads(l) for l in open(f)] if os.path.exists(f) else []

# ---- companies
comp = {}
for d in jl("classified.jsonl"):
    if d["fit"]: comp[d["url"]] = d
manual = {r["company_domain"]: r for r in csv.DictReader(open(os.path.join(REPO, "companies_seed.csv")))}
alias = {"limblecmms.com": "limble.com"}
for dom, r in manual.items():
    key = alias.get(dom, dom)
    base = comp.get(key, {})
    comp[key] = {**base, "url": key, "company_name": r["company_name"], "_cat": r["category"], "sub_category": r["sub_category"],
                 "city": r["hq_city"], "region_code": r["hq_state"], "employee_count": r["employee_range"],
                 "_manual_evidence": r["manufacturing_evidence_url"], "_manual_note": r["notes"], "fit_conf": "High",
                 "fit_score": base.get("fit_score", 0), "evidence_snippet": r["evidence_summary"]}
ver = {d["domain"]: d for d in jl("raw/verify.jsonl")}

# ---- emails
qe = {}
for d in jl("raw/emails.jsonl"):
    if d.get("data") and d["data"].get("email"): qe[d["_li"]] = d["data"]
mo = {}
for d in jl("raw/molt.jsonl"):
    r = d.get("results") or {}
    if r.get("email"): mo[d["_li"]] = r

def recent(s, days=90):
    try: return (TODAY - datetime.date.fromisoformat(s[:10])).days <= days
    except Exception: return False

COLS = ["company_name", "company_domain", "category", "sub_category", "hq_city", "hq_state", "employee_range",
        "manufacturing_evidence_url", "person_full_name", "first_name", "last_name", "title", "person_location",
        "linkedin_url", "person_source_url", "confidence", "notes",
        "email", "email_source", "email_verified_date", "title_tier", "company_fit_score"]
rows = []; per_comp = Counter()
for p in jl("raw/selected.jsonl"):
    dom = p["company_url"]; c = comp.get(dom)
    if not c: continue
    li = p.get("employee_linkedin") or ""
    q = qe.get(li); m = mo.get(li)
    qe_email = (q or {}).get("email"); mo_email = (m or {}).get("email")
    notes = []
    if qe_email and mo_email:
        if qe_email.lower() == mo_email.lower():
            email, src, vdate = qe_email, "QuickEnrich+MoltSets (match)", max(q.get("email_verification_date") or "", m.get("last_validated_at") or "")
        else:
            email, src, vdate = qe_email, "QuickEnrich", q.get("email_verification_date") or ""
            notes.append(f"MoltSets returned a different email ({mo_email})")
    elif qe_email:
        email, src, vdate = qe_email, "QuickEnrich", q.get("email_verification_date") or ""
    elif mo_email:
        email, src, vdate = mo_email, f"MoltSets (risk {m.get('risk_score','?')})", m.get("last_validated_at") or ""
    else:
        email, src, vdate = "", "", ""; notes.append("no email found in QuickEnrich or MoltSets")
    if email and email.split("@")[-1].lower() not in (dom, c.get("email_domain", ""), c.get("final_email_domain", "")):
        notes.append(f"email domain differs from company domain")
    v = ver.get(dom) or ver.get(alias.get(dom, ""), {})
    live_ok = bool(v) and v.get("status") == 200 and v.get("mfg_mentions", 0) > 0
    ev_url = c.get("_manual_evidence") or (v.get("final_url") if live_ok else f"https://{dom}/")
    if c.get("_manual_evidence"): live_ok = True  # hand-verified in phase 1
    elif not v: notes.append("homepage live check not run")
    elif v.get("status") != 200: notes.append(f"homepage did not load live (HTTP {v.get('status')}); evidence from QuickEnrich homepage crawl")
    elif v.get("mfg_mentions", 0) == 0: notes.append("live homepage has no 'manufactur*' mention; evidence from crawl/service list")
    if c.get("_manual_note"): notes.append(c["_manual_note"])
    if c.get("weak_signal"): notes.append("weaker manufacturing signal: equipment type found on homepage only, not in company service list - review fit")
    if c.get("employee_count") == "1000 - 4999": notes.append("employee range 1000-4999 may exceed 2,000 cap")
    if c.get("employee_count") in ("5000 - 9999", ">10000"): notes.append("large company (5,000+ employees) - outside 20-2,000 size filter; max 5 contacts kept")
    if p.get("_loc_unknown"): notes.append("person location not provided by source")
    if p["_tier"] == 2: notes.append("tier-2 title (manager-level)")
    if c.get("evidence_snippet"): notes.append("evidence: " + c["evidence_snippet"][:160])
    notes.append("person sourced from QuickEnrich B2B database; LinkedIn profile not fetched")
    comp_strong = c.get("fit_conf") in ("High", "Medium") and live_ok
    email_strong = src.startswith("QuickEnrich+MoltSets") or (email and recent(vdate))
    if comp_strong and email_strong and p["_tier"] == 1: conf = "High"
    elif email and (comp_strong or live_ok) : conf = "Medium"
    else: conf = "Low"
    fn, ln = (p.get("first_name") or "").strip(), (p.get("last_name") or "").strip()
    rows.append({"company_name": c.get("company_name"), "company_domain": dom, "category": c["_cat"],
        "sub_category": c.get("sub_category"), "hq_city": c.get("city"), "hq_state": c.get("region_code"),
        "employee_range": c.get("employee_count"), "manufacturing_evidence_url": ev_url,
        "person_full_name": f"{fn} {ln}".strip(), "first_name": fn, "last_name": ln, "title": p.get("title"),
        "person_location": p.get("locality") or "", "linkedin_url": li, "person_source_url": li,
        "confidence": conf, "notes": "; ".join(notes), "email": email, "email_source": src,
        "email_verified_date": vdate, "title_tier": p["_tier"], "company_fit_score": c.get("fit_score")})
    per_comp[dom] += 1

# dedupe emails (same person under two domains)
seen = set(); final = []; capc = Counter()
for r in sorted(rows, key=lambda r: ({"High": 0, "Medium": 1, "Low": 2}[r["confidence"]], r["title_tier"], not r["email"])):
    k = r["email"].lower() if r["email"] else r["linkedin_url"].lower()
    if k and k in seen: continue
    if r["employee_range"] in ("5000 - 9999", ">10000"):
        if capc[r["company_domain"]] >= 5: continue
        capc[r["company_domain"]] += 1
    seen.add(k); final.append(r)
final.sort(key=lambda r: (r["category"], r["company_name"] or "", r["title_tier"], r["person_full_name"]))
with open(os.path.join(REPO, "sellers_to_manufacturers.csv"), "w", newline="") as f:
    w = csv.DictWriter(f, COLS); w.writeheader(); w.writerows(final)

cnt = Counter(r["company_domain"] for r in final)
CC = ["company_name", "company_domain", "category", "sub_category", "hq_city", "hq_state", "employee_range",
      "manufacturing_evidence_url", "evidence_live_check", "company_fit_confidence", "contacts_found", "notes"]
with open(os.path.join(REPO, "companies.csv"), "w", newline="") as f:
    w = csv.DictWriter(f, CC); w.writeheader()
    for dom, c in sorted(comp.items(), key=lambda x: (x[1]["_cat"], x[1].get("company_name") or "")):
        v = ver.get(dom, {})
        live = "manual" if c.get("_manual_evidence") else (f"HTTP {v.get('status')}, {v.get('mfg_mentions')} mfg mentions" if v else "not run")
        ok = c.get("_manual_evidence") or (v.get("status") == 200 and v.get("mfg_mentions", 0) > 0)
        w.writerow({"company_name": c.get("company_name"), "company_domain": dom, "category": c["_cat"], "sub_category": c.get("sub_category"),
            "hq_city": c.get("city"), "hq_state": c.get("region_code"), "employee_range": c.get("employee_count"),
            "manufacturing_evidence_url": c.get("_manual_evidence") or (v.get("final_url") if ok else f"https://{dom}/"),
            "evidence_live_check": live, "company_fit_confidence": c.get("fit_conf"), "contacts_found": cnt.get(dom, 0),
            "notes": "; ".join(x for x in [c.get("_manual_note") or "", ("evidence: " + (c.get("evidence_snippet") or "")[:160]) if c.get("evidence_snippet") else ""] if x)})

# summary
print("companies:", len(comp), "| with contacts:", sum(1 for d in comp if cnt.get(d)))
print("contacts:", len(final), "| with email:", sum(1 for r in final if r["email"]))
for cat in ("Commodity", "Software", "Product"):
    cs = [d for d, c in comp.items() if c["_cat"] == cat]; rs = [r for r in final if r["category"] == cat]
    print(f"{cat}: companies {len(cs)}, with contacts {sum(1 for d in cs if cnt.get(d))}, contacts {len(rs)}, emails {sum(1 for r in rs if r['email'])}")
print("confidence:", Counter(r["confidence"] for r in final))
print("email source:", Counter(r["email_source"].split(' (')[0] if r['email_source'] else 'none' for r in final))
print("title tier:", Counter(r["title_tier"] for r in final))
