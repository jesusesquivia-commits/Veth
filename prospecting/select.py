"""Filter raw contacts to the ICP titles + US person location; write raw/selected.jsonl (input for email enrichment)."""
import json, re, os

T1_SEN = re.compile(r"\b(chief|cmo|vp|v\.p\.|vice[ -]president|svp|evp|director|head)\b", re.I)
T_FUNC = re.compile(r"marketing|\bcmo\b|business (& |and )?(\w+ )?development|market development|\bgrowth\b|demand gen", re.I)
T2_SEN = re.compile(r"\b(manager|mgr|lead)\b", re.I)
T_EXCL = re.compile(r"\b(assistant|intern|coordinator|specialist|analyst|account executive|representative|student|former|retired|board member|advisor)\b", re.I)

def tier(title):
    t = title or ""
    if not T_FUNC.search(t) or T_EXCL.search(t): return None
    if T1_SEN.search(t): return 1
    if T2_SEN.search(t): return 2
    return None

def us_person(loc):
    if not loc: return None  # unknown
    return "United States" in loc

fit = set(); big = set()
for l in open("classified.jsonl"):
    d = json.loads(l)
    if d["fit"]:
        fit.add(d["url"])
        if d.get("employee_count") in ("5000 - 9999", ">10000"): big.add(d["url"])
from collections import Counter
bigc = Counter()
fit |= {l.strip() for l in open("domains_all.txt") if l.strip()}

seen_li, seen_nc = set(), set()
out = open("raw/selected.jsonl", "w")
stats = {"raw": 0, "title": 0, "nonus": 0, "dup": 0, "kept": 0, "kept_email": 0}
for f, src_tier in (("raw/contacts.jsonl", 1), ("raw/contacts_t2.jsonl", 2)):
    if not os.path.exists(f): continue
    for l in open(f):
        d = json.loads(l); stats["raw"] += 1
        tr = tier(d.get("title"))
        if tr is None: stats["title"] += 1; continue
        if d.get("company_url") not in fit: stats["title"] += 1; continue
        us = us_person(d.get("locality"))
        if us is False: stats["nonus"] += 1; continue
        li = (d.get("employee_linkedin") or "").rstrip("/").lower()
        nc = ((d.get("first_name") or "").lower(), (d.get("last_name") or "").lower(), d.get("company_url"))
        if (li and li in seen_li) or nc in seen_nc: stats["dup"] += 1; continue
        if d.get("company_url") in big:
            if bigc[d["company_url"]] >= 6: stats["dup"] += 1; continue
            bigc[d["company_url"]] += 1
        seen_li.add(li); seen_nc.add(nc)
        d["_tier"] = tr; d["_loc_unknown"] = us is None
        out.write(json.dumps(d) + "\n"); stats["kept"] += 1; stats["kept_email"] += bool(d.get("has_email"))
print(stats)
