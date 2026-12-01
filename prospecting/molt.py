import os,json,requests,time,sys
from concurrent.futures import ThreadPoolExecutor
H={"Authorization":"Bearer "+os.environ["MOLTSETS_API_KEY"],"User-Agent":"veth-research/1.0","Content-Type":"application/json"}
seen=set()
if os.path.exists("raw/molt.jsonl"): seen={json.loads(l)["_li"] for l in open("raw/molt.jsonl")}
todo=[]
for l in open("raw/selected.jsonl"):
    li=json.loads(l).get("employee_linkedin")
    if li and li not in seen: todo.append(li); seen.add(li)
def one(li):
    for a in range(5):
        try:
            r=requests.post("https://api.moltsets.com/api/v1/tools/linkedin_to_business_email",headers=H,json={"linkedin_url":li},timeout=90)
            if r.status_code==429: time.sleep(10*(a+1)); continue
            return li,r.json()
        except Exception as e: time.sleep(5*(a+1))
    return li,{}
out=open("raw/molt.jsonl","a")
with ThreadPoolExecutor(8) as ex:
    for k,(li,j) in enumerate(ex.map(one,todo)):
        out.write(json.dumps({"_li":li,"results":j.get("results"),"error":j.get("error"),"status":j.get("status")})+"\n")
        if k%200==0: out.flush(); print("molt",k,"/",len(todo),flush=True)
out.flush()
