import json,re,html,urllib.parse,time,collector as c,os
idx=json.loads(c.patient_get("https://index.commoncrawl.org/collinfo.json",time.time()+300))
S={}
for crawl in idx[:3]:
    for dom in("zohorecruit.in","zohorecruit.com","darwinbox.in","keka.com"):
        q=crawl["cdx-api"]+"?"+urllib.parse.urlencode({"url":"*."+dom,"output":"json","fl":"url"})
        try:
            for l in c.patient_get(q,time.time()+100).decode('utf-8','replace').splitlines():
                u=urllib.parse.urlsplit(json.loads(l)["url"]);S.setdefault(dom,{}).setdefault(u.netloc,[]).append(u.path)
        except Exception as e: print(crawl["id"],dom,repr(e)[:80],flush=True)
        time.sleep(2)
out={'names':{d:{h:p[:2] for h,p in v.items()} for d,v in S.items()},'pages':[]}
Z=[h for d in("zohorecruit.in","zohorecruit.com") for h in S.get(d,{})]
print(len(Z),Z[:200],flush=True); print('keka',len(S.get('keka.com',{})),list(S.get('keka.com',{}).items())[:15]); print('darwin',list(S.get('darwinbox.in',{}))[:20])
n=0
for h in Z[:40]:
    try:
        if not c.allowed(f"https://{h}/jobs/Careers"): continue
        b=c.quick_get(f"https://{h}/jobs/Careers").decode('utf-8','replace')
        ids=re.findall(r'<input[^>]*type="hidden"[^>]*id="(\w+)"',b)+re.findall(r"<input[^>]*id='(\w+)'",b)
        m=re.search(r'id="jobs"[^>]*value="([^"]*)"|value="([^"]*)"[^>]*id="jobs"',b) or re.search(r"id='jobs'[^>]*value='([^']*)'",b)
        x=html.unescape(next((g for g in m.groups() if g),'')) if m else ''
        J=json.loads(x) if x else None
        print(h,len(b),ids[:8],len(J) if J is not None else None,{k:str(v)[:60] for k,v in J[0].items()} if J and n<3 else [(j.get('Posting_Title'),j.get('City'),j.get('Country')) for j in (J or [])[:3]],flush=True)
        if J: n+=1
        elif n<1 and len(b)>5000: i=b.find('osting_Title'); print('CTX',b[max(0,i-400):i+700])
    except Exception as e: print(h,repr(e)[:100],flush=True)
os.makedirs('texts',exist_ok=True); json.dump(out,open('texts/src.json','w'),indent=1)
