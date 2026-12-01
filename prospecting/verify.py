"""Live-check each company's evidence URL (homepage): did it load, and does it mention manufacturing?
input: domains on stdin; output: raw/verify.jsonl (appends, skips done)"""
import sys, json, os, re, requests
from concurrent.futures import ThreadPoolExecutor
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"}
done = set()
if os.path.exists("raw/verify.jsonl"):
    done = {json.loads(l)["domain"] for l in open("raw/verify.jsonl")}
doms = [l.strip() for l in sys.stdin if l.strip() and l.strip() not in done]
RX = re.compile(r"manufactur\w*", re.I)

def one(d):
    for u in (f"https://www.{d}/", f"https://{d}/"):
        try:
            r = requests.get(u, headers=UA, timeout=25, allow_redirects=True)
            t = r.text[:2_000_000]
            return {"domain": d, "url": u, "final_url": r.url, "status": r.status_code, "mfg_mentions": len(RX.findall(t))}
        except Exception as e:
            err = type(e).__name__
    return {"domain": d, "url": f"https://{d}/", "final_url": "", "status": 0, "mfg_mentions": 0, "error": err}

out = open("raw/verify.jsonl", "a")
with ThreadPoolExecutor(32) as ex:
    for i, r in enumerate(ex.map(one, doms)):
        out.write(json.dumps(r) + "\n")
        if i % 200 == 0: out.flush(); print("verified", i, "/", len(doms), flush=True)
out.flush()
