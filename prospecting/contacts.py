"""Find title-matched US contacts for fit companies (QuickEnrich contact-finder), then fetch emails (employees/search by LinkedIn).
usage: python3 contacts.py find domains.txt   -> raw/contacts.jsonl
       python3 contacts.py emails             -> raw/emails.jsonl"""
import os, sys, json, time, re, requests
from concurrent.futures import ThreadPoolExecutor
H = {"Authorization": "Bearer " + os.environ["QUICKENRICH_API_KEY"], "Content-Type": "application/json", "Accept": "application/json"}
B = "https://app.quickenrich.io/api"
TITLES = ["VP Marketing", "VP of Marketing", "Vice President Marketing", "Vice President of Marketing", "Vice President, Marketing",
          "SVP Marketing", "Director of Marketing", "Marketing Director", "Director, Marketing", "Head of Marketing",
          "Chief Marketing Officer", "CMO", "Director of Product Marketing", "Director of Marketing Communications",
          "Director of Digital Marketing", "Director of Industry Marketing", "Director of Strategic Marketing",
          "VP Business Development", "VP of Business Development", "Vice President Business Development",
          "Vice President of Business Development", "Vice President, Business Development", "Director of Business Development",
          "Business Development Director", "Director, Business Development", "Head of Business Development",
          "VP Sales & Marketing", "VP of Sales and Marketing", "Vice President of Sales and Marketing", "Director of Sales and Marketing",
          "VP Marketing & Business Development", "Director of Marketing & Business Development", "Director of Market Development",
          "VP Market Development", "Head of Growth"]

TITLES2 = ["Marketing Manager", "Senior Marketing Manager", "Sr. Marketing Manager", "Business Development Manager",
           "Senior Business Development Manager", "Sr. Business Development Manager", "Product Marketing Manager",
           "Marketing Communications Manager", "Industrial Marketing Manager", "Market Development Manager",
           "Digital Marketing Manager", "Strategic Marketing Manager", "Marketing & Business Development Manager",
           "Business Development Lead", "Marketing Lead", "Head of Demand Generation", "Demand Generation Manager"]
TIER = os.environ.get("TIER", "1")
if TIER == "2": TITLES = TITLES2
SUF = "" if TIER == "1" else "_t2"

def post(path, body):
    for a in range(6):
        try:
            r = requests.post(B + path, headers=H, json=body, timeout=180)
            if r.status_code == 429: time.sleep(10 * (a + 1)); continue
            return r.json()
        except Exception as e:
            print("retry", e, file=sys.stderr); time.sleep(5 * (a + 1))
    return {}

def get(path, params):
    for a in range(6):
        try:
            r = requests.get(B + path, headers=H, params=params, timeout=120)
            if r.status_code == 429: time.sleep(10 * (a + 1)); continue
            return r.json()
        except Exception as e:
            print("retry", e, file=sys.stderr); time.sleep(5 * (a + 1))
    return {}

def find(domfile):
    doms = [l.strip() for l in open(domfile) if l.strip()]
    done = set()
    if os.path.exists("raw/contacts_done"+SUF+".txt"): done = set(open("raw/contacts_done"+SUF+".txt").read().split())
    doms = [d for d in doms if d not in done]
    out = open("raw/contacts"+SUF+".jsonl", "a"); dl = open("raw/contacts_done"+SUF+".txt", "a")
    for i in range(0, len(doms), 50):
        batch = doms[i:i + 50]; cursor = None; n = 0
        while True:
            b = {"company_url": {"include": batch}, "title": {"include": TITLES}, "country_code": {"include": ["US"]}, "per_page": 100}
            if cursor: b["cursor"] = cursor
            j = post("/employees/contact-finder", b)
            for d in j.get("data") or []: out.write(json.dumps(d) + "\n"); n += 1
            m = j.get("meta", {})
            if not j.get("success"): print("ERR", j.get("message"), flush=True)
            if not m.get("has_more") or not m.get("next_cursor"): break
            cursor = m["next_cursor"]
        out.flush(); dl.write("\n".join(batch) + "\n"); dl.flush()
        print(f"batch {i//50+1}/{(len(doms)+49)//50} contacts {n}", flush=True)

def emails():
    seen = set()
    if os.path.exists("raw/emails.jsonl"):
        for l in open("raw/emails.jsonl"): seen.add(json.loads(l)["_li"])
    todo = []
    for l in open("raw/selected.jsonl"):
        d = json.loads(l); li = d.get("employee_linkedin")
        if li and d.get("has_email") and li not in seen: todo.append(li); seen.add(li)
    out = open("raw/emails.jsonl", "a")
    def one(li):
        j = get("/employees/search", {"linkedin_url": li}); return li, j
    with ThreadPoolExecutor(6) as ex:
        for k, (li, j) in enumerate(ex.map(one, todo)):
            out.write(json.dumps({"_li": li, "success": j.get("success"), "message": j.get("message"), "data": j.get("data")}) + "\n")
            if k % 100 == 0: out.flush(); print("emails", k, "/", len(todo), flush=True)
    out.flush()

if __name__ == "__main__":
    if sys.argv[1] == "find": find(sys.argv[2])
    else: emails()
