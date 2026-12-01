"""Score each discovered company for 'sells TO manufacturers' fit and assign sub-category.
Input: ${SRC:-raw/companies.jsonl}  Output: classified.jsonl (all, with fit fields)"""
import json, re, sys

STRONG = {
 "for_manufacturers": r"\b(for|help(s|ing)?|serv(e|es|ing)|empower(s|ing)?|enable(s)?|trusted by|built for|designed for)\s+(\w+\s+){0,3}manufacturers\b",
 "manufacturers_like": r"\bmanufacturers (of all sizes|rely|trust|like you|use|choose|across)\b",
 "mfg_ops": r"\bmanufacturing (operations|companies|industry|customers|execution|erp|software|plants?|facilit\w+|processes|environments?|businesses|sector|clients|teams|intelligence|analytics)\b",
 "shop_floor": r"\b(shop|plant|factory)[ -]floor\b",
 "factory": r"\bfactor(y|ies)\b",
 "production": r"\bproduction (lines?|floor|scheduling|planning|efficiency|downtime|environments?|monitoring)\b",
 "job_shops": r"\b(machine|job) shops?\b",
 "fabricators": r"\bfabricators\b",
 "oems": r"\bOEMs?\b",
 "mro": r"\bMRO\b",
 "industrial_x": r"\bindustrial (customers|manufactur\w+|automation|applications|iot|equipment|markets?|companies|users|facilities|maintenance)\b",
 "smart_mfg": r"\b(smart manufacturing|industry 4\.0|iiot|digital factory|connected factory)\b",
 "discrete_process": r"\b(discrete|process|contract|batch) manufactur\w+",
 "molders": r"\b(molders|extruders|converters|compounders|processors of plastics|plastics processors|metal formers|stampers|machinists)\b",
 "machining": r"\b(machining|metalworking|metal cutting)\b",
 "maint": r"\b(predictive maintenance|unplanned downtime|asset reliability|preventive maintenance|OEE)\b",
 "mfg_sw": r"\b(MES|ERP|PLM|CMMS|EAM|QMS|MRP|CAD/CAM|CAM software)\b",
 "industries_served": r"\b(industries|markets) (we )?serv(e|ed)\b",
}
STRONG = {k: re.compile(v, re.I) for k, v in STRONG.items()}
MFG_WORD = re.compile(r"\bmanufactur\w*", re.I)

NEG = re.compile(r"\b(staffing|recruit\w*|talent acquisition|marketing agency|digital agency|advertising|web design|seo services|real estate|restaurant|dental|law firm|insurance (agency|broker)|church|k-12|tutoring|hotel|wedding|salon|cannabis dispensar|mortgage|payroll services)\b", re.I)
# suppliers of finished parts / contract services rather than ICP categories
CONTRACT = re.compile(r"\b(contract manufactur\w*|injection molding services|custom (injection )?mold(ing|er)|cnc machining services|precision machin(ing|ed) (services|parts|components)|machine shop|metal fabrication services|custom fabrication|private label|co-?packing|stamping services|job shop services)\b", re.I)

SUB = {
 "Software": [
  ("ERP", r"\b(ERP|enterprise resource planning|MRP)\b"),
  ("MES", r"\b(MES|manufacturing execution|production tracking|shop floor control)\b"),
  ("CMMS/EAM", r"\b(CMMS|EAM|maintenance management|asset management software|work order)\b"),
  ("PLM", r"\b(PLM|product lifecycle|BOM management)\b"),
  ("QMS", r"\b(QMS|quality management (system|software)|SPC|statistical process control|CAPA)\b"),
  ("Industrial IoT / analytics", r"\b(IIoT|industrial iot|machine monitoring|predictive maintenance|condition monitoring|OEE|industrial (data|ai|analytics))\b"),
  ("CAD/CAM", r"\b(CAD|CAM|CNC programming|simulation software|toolpath|nesting software)\b"),
  ("Quoting/CPQ", r"\b(quoting|CPQ|estimating software|configure price quote)\b"),
  ("Supply chain / inventory", r"\b(supply chain|inventory (management|optimization)|procurement|sourcing platform|warehouse management|WMS|demand planning)\b"),
 ],
 "Commodity": [
  ("Industrial gases", r"\b(industrial gas(es)?|nitrogen|argon|oxygen|co2|specialty gases|welding gas)\b"),
  ("Lubricants & fluids", r"\b(lubricants?|metalworking fluids?|cutting fluids?|greases?|industrial oils?|coolants?)\b"),
  ("Resins & plastics", r"\b(resins?|thermoplastics?|polymers?|compounds?|masterbatch|pellets|polyethylene|polypropylene|nylon|plastic (sheet|film|materials))\b"),
  ("Metals", r"\b(steel|aluminum|aluminium|stainless|copper|brass|titanium|nickel alloys?|metal service|bar stock|plate|tubing|wire rod|alloys?)\b"),
  ("Chemicals", r"\b(chemicals?|solvents?|acids?|surfactants?|additives?|specialty chemical|chemical distribut\w+|catalysts?)\b"),
  ("Coatings & adhesives", r"\b(coatings?|adhesives?|sealants?|paints?|powder coat\w*)\b"),
  ("Packaging materials", r"\b(packaging|corrugated|stretch film|labels?|containers?|pallets?|crates?|foam packaging|boxes)\b"),
  ("Rubber & elastomers", r"\b(rubber|elastomers?|silicone|urethane)\b"),
  ("Abrasives & minerals", r"\b(abrasives?|minerals?|grinding wheels?|refractor\w+)\b"),
  ("Paper & fiber", r"\b(paper|paperboard|pulp|nonwovens?|fibers?)\b"),
 ],
 "Product": [
  ("CNC & machine tools", r"\b(CNC|machine tools?|machining centers?|lathes?|mills?|press brakes?|laser cutt\w+|waterjet|EDM|grinders?)\b"),
  ("Automation & robotics", r"\b(robot\w*|automation|cobots?|end of arm|integrator|machine vision|PLCs?)\b"),
  ("Sensors & controls", r"\b(sensors?|controls?|instrumentation|encoders?|switches|drives|motion control|HMI|transmitters?)\b"),
  ("Material handling", r"\b(material handling|conveyors?|forklifts?|hoists?|cranes?|lift tables?|racking|AGVs?|AMRs?|palletiz\w+)\b"),
  ("Tooling & cutting tools", r"\b(cutting tools?|tooling|end mills?|inserts?|drills?|fixtures?|workholding|dies|molds?)\b"),
  ("Safety equipment", r"\b(safety (equipment|products)|PPE|machine guarding|gloves|fall protection|eyewear)\b"),
  ("MRO supplies & distribution", r"\b(MRO|industrial (supply|supplies|distribut\w+)|bearings?|fasteners?|power transmission|hydraulics?|pneumatics?)\b"),
  ("Test & measurement", r"\b(metrology|CMM|measurement|inspection|testing equipment|gauges?|calibration)\b"),
  ("Welding & cutting", r"\b(welding|welders?|plasma)\b"),
  ("Process & industrial equipment", r"\b(pumps?|compressors?|blowers?|dust collect\w+|mixers?|dryers?|chillers?|industrial (equipment|machinery)|ovens?|furnaces?)\b"),
 ],
}
SUB = {c: [(n, re.compile(p, re.I)) for n, p in v] for c, v in SUB.items()}

def classify(d):
    text = (d.get("home_page_text") or "") + " "
    svc = d.get("services") or ""
    blob = text + " " + str(svc) + " " + (d.get("bio_li_snippet") or "")
    hits = sorted(k for k, rx in STRONG.items() if rx.search(blob))
    mfg_n = len(MFG_WORD.findall(blob))
    cat = d["_cat"]
    # sub-category: prefer services list, fall back to text
    sub, sub_src = None, None
    for src, s in (("services", str(svc)), ("homepage", text)):
        scores = [(len(rx.findall(s)), n) for n, rx in SUB[cat]]
        scores = [x for x in scores if x[0] > 0]
        if scores:
            sub = max(scores)[1]; sub_src = src; break
    neg = bool(NEG.search(str(svc) + " " + d.get("company_name", "")))
    contract = len(CONTRACT.findall(str(svc))) >= 1 and cat != "Software"
    if cat == "Commodity":
        parts = re.search(r"injection mold|molding|thermoform|plating|machining|assembly|custom \w+ manufactur|engineering design|construction|blow mold|rotational|extrusion services|stamping|fabrication", str(svc), re.I)
        materials = re.search(r"distribut|resin|compound|raw material|supplier of|wholesale|chemical|lubricant|fluid|gas|steel|aluminum|alloy|metal service|adhesive|coating|corrugated|film", str(svc), re.I)
        if parts and not (materials and re.search(r"distribut|supplier|wholesale", str(svc), re.I)):
            contract = True
        if sub_src != "services":
            contract = True  # commodity must name the material in its own service list
    if cat == "Product":
        shop = re.search(r"cnc (milling|turning|machining)|precision (cnc )?machin|sheet metal fabricat|metal fabricat|fabricator|metal stamping|precision grinding|5-axis|swiss (machining|turning)|machined (parts|components)|contract|custom (parts|components)|build to print|job shop", str(svc), re.I)
        sells = re.search(r"machine tools? (sales|dealer|distribut)|equipment sales|distribut|dealer|machines\b|rebuild|retrofit|automation|robot|sensor|controls|conveyor|tooling|cutting tools|abrasive|software", str(svc), re.I)
        if shop and not sells: contract = True
    US = {"AL","AK","AZ","AR","CA","CO","CT","DE","FL","GA","HI","ID","IL","IN","IA","KS","KY","LA","ME","MD","MA","MI","MN","MS","MO","MT","NE","NV","NH","NJ","NM","NY","NC","ND","OH","OK","OR","PA","RI","SC","SD","TN","TX","UT","VT","VA","WA","WV","WI","WY","DC","PR"}
    foreign = (d.get("region_code") not in US) or bool(re.search(r"\.(au|in|uk|de|cn|ca|mx|br|it|fr|es|nl|jp|kr|sg|ae|pk|tr|pl|se|ch|za|nz|ie|my|th|vn|id|ph|tw|hk|ru)$", d.get("url",""))) or bool(re.search(r"pvt|private limited|gmbh|s\.a\.|ltda|s\.r\.l|b\.v\.", d.get("company_name",""), re.I))
    contract = contract or foreign
    weak = False
    if cat == "Product" and sub_src != "services" and (len(hits) + min(mfg_n, 10) / 5) < 4.5:
        weak = True  # weak product signal: equipment type not in own service list -> keep as Low
    score = len(hits) + min(mfg_n, 10) / 5
    need = 3.5 if cat == "Software" else 3
    fit = (score >= need) and not neg and not contract and sub is not None
    if cat == "Software" and not re.search(r"manufactur|industrial|factory|shop floor|plant", str(svc), re.I) and len(hits) < 5:
        fit = False  # software must show mfg focus in its service list or very strong homepage signal
    conf = "High" if score >= 7 else ("Medium" if score >= 4.5 else "Low")
    if weak: conf = "Low"
    # evidence snippet
    snip = ""
    for k in hits:
        m = STRONG[k].search(text)
        if m:
            a = max(0, m.start() - 60); snip = text[a:m.end() + 60].replace("\n", " ").strip(); break
    return dict(fit=fit, fit_score=round(score, 1), fit_hits=hits, mfg_mentions=mfg_n, sub_category=sub,
                sub_src=sub_src, weak_signal=weak, neg=neg, contract=contract, fit_conf=conf, evidence_snippet=snip)

if __name__ == "__main__":
    out = open(__import__("os").environ.get("OUT","classified.jsonl"), "w")
    n = fit = 0
    from collections import Counter
    c = Counter()
    for l in open(__import__("os").environ.get("SRC","raw/companies.jsonl")):
        d = json.loads(l); r = classify(d); d.update(r); d.pop("home_page_text", None)
        out.write(json.dumps(d) + "\n"); n += 1
        if r["fit"]: fit += 1; c[d["_cat"]] += 1
    print("total", n, "fit", fit, dict(c))
