import os,requests,json,time,sys
H={"Authorization":"Bearer "+os.environ["QUICKENRICH_API_KEY"],"Content-Type":"application/json","Accept":"application/json"}
SZ=["20 - 99","100 - 249","250 - 499","500 - 999","1000 - 4999"]
CAT={
"Software":["Software Development","IT Services and IT Consulting","Information Technology & Services","IT System Custom Software Development","Embedded Software Products","Technology, Information and Internet"],
"Commodity":["Wholesale Metals and Minerals","Wholesale Chemical and Allied Products","Chemical Manufacturing","Chemical Raw Materials Manufacturing","Plastics Manufacturing","Plastics and Rubber Product Manufacturing","Packaging and Containers Manufacturing","Packaging & Containers","Primary Metal Manufacturing","Paint, Coating, and Adhesive Manufacturing","Oil and Coal Product Manufacturing","Wholesale Petroleum and Petroleum Products","Wholesale Paper Products","Artificial Rubber and Synthetic Fiber Manufacturing","Metal Treatments","Rubber Products Manufacturing"],
"Product":["Industrial Machinery Manufacturing","Automation Machinery Manufacturing","Machinery Manufacturing","Metalworking Machinery Manufacturing","Wholesale Machinery","Measuring and Control Instrument Manufacturing","Robotics Engineering","Electrical Equipment Manufacturing","Cutlery and Handtool Manufacturing","Wholesale","Wholesale Hardware, Plumbing, Heating Equipment","Wholesale Appliances, Electrical, and Electronics","Commercial and Industrial Machinery Maintenance","Business Supplies and Equipment","Engines and Power Transmission Equipment Manufacturing","Metal Valve, Ball, and Roller Manufacturing","Abrasives and Nonmetallic Minerals Manufacturing"],
}
KWS=["manufacturers","manufacturing","OEMs","machine shops","fabricators","industrial"]
out=open("raw/companies.jsonl","a")
seen=set()
for cat,inds in CAT.items():
  for ind in inds:
    for kw in KWS:
      cursor=None;n=0
      while True:
        b={"industry":{"include":[ind]},"country_code":{"include":["US"]},"number_of_employees":{"include":SZ},"home_page_text":{"include":[kw]},"per_page":100,"include_full_text":True}
        if cursor: b["cursor"]=cursor
        for a in range(5):
          try:
            r=requests.post("https://app.quickenrich.io/api/companies/company-finder",headers=H,json=b,timeout=180); j=r.json(); break
          except Exception as e:
            print("retry",e,file=sys.stderr); time.sleep(5*(a+1)); j={}
        data=j.get("data") or []
        for d in data:
          d["_cat"]=cat; d["_ind_q"]=ind; d["_kw"]=kw
          k=d.get("url")
          if k in seen: continue
          seen.add(k); out.write(json.dumps(d)+"\n"); n+=1
        out.flush()
        m=j.get("meta",{})
        if not m.get("has_more") or not m.get("next_cursor"): 
          if not data and j.get("message") and not j.get("success"): print("ERR",ind,kw,j.get("message"),flush=True)
          break
        cursor=m["next_cursor"]
      print(cat,ind,kw,"new",n,"total",len(seen),flush=True)
