import json,re,time,urllib.parse,collector as c
from concurrent.futures import ThreadPoolExecutor
idx=json.loads(c.patient_get("https://index.commoncrawl.org/collinfo.json",time.time()+600))[0]["cdx-api"]
DOM=["keka.com","zohorecruit.in","zohorecruit.com","darwinbox.in","freshteam.com","recruitee.com","breezy.hr","bamboohr.com","teamtailor.com","pinpointhq.com","myworkdayjobs.com","apply.workable.com","jobs.personio.de","applytojob.com","turbohire.co","peoplestrong.com","springrecruit.com","jobsoid.com","greythr.com","hirehive.com","oorwin.com"]
def names(dom):
    q=idx+"?"+urllib.parse.urlencode({"url":("*." if dom!="apply.workable.com" else "")+dom+("/*" if dom=="apply.workable.com" else ""),"output":"json","fl":"url","pageSize":"1"})
    try:
        p=json.loads(c.patient_get(q+"&showNumPages=true",time.time()+200))["pages"]; S={}
        for i in sorted({0,p//3,p//2,p-1}) if p else []:
            for l in c.patient_get(f"{q}&page={i}",time.time()+200).decode('utf-8','replace').splitlines():
                u=json.loads(l)["url"]; x=urllib.parse.urlsplit(u); k=x.path.split('/')[1] if dom=="apply.workable.com" and x.path.count('/') else x.netloc; S.setdefault(k,[]).append(u)
            time.sleep(2)
        return p,S
    except Exception as e: return repr(e)[:120],{}
API={"recruitee.com":"https://{h}/api/offers/","breezy.hr":"https://{h}/json","bamboohr.com":"https://{h}/careers/list","teamtailor.com":"https://{h}/jobs.rss","pinpointhq.com":"https://{h}/postings.json","apply.workable.com":"https://apply.workable.com/api/v1/widget/accounts/{h}","jobs.personio.de":"https://{h}/xml","keka.com":"https://{h}/careers","zohorecruit.in":"https://{h}/jobs/Careers","zohorecruit.com":"https://{h}/jobs/Careers","darwinbox.in":"https://{h}/ms/candidate/careers","freshteam.com":"https://{h}/jobs","applytojob.com":"https://{h}/apply","jobsoid.com":"https://{h}/api/v1/jobs"}
out={}
for d in DOM:
    p,S=names(d); r=out[d]={"pages":p,"names":len(S),"sample":{k:v[:3] for k,v in list(S.items())[:12]},"tests":[]}
    for h in [k for k in S if k not in('www.'+d,d,'')][1:40:6][:6]:
        if d not in API: break
        u=API[d].format(h=h)
        try:
            ok=c.allowed(u); t={"u":u,"robots":ok}
            if ok:
                b=c.quick_get(u).decode('utf-8','replace'); t.update(len=len(b),jsonld='JobPosting' in b,head=re.sub(r'\s+',' ',b[:500]),india=len(re.findall(r'\bIndia\b',b)))
        except Exception as e: t={"u":u,"err":repr(e)[:100]}
        r["tests"].append(t)
    print(d,p,len(S),[ (t.get('robots'),t.get('len'),t.get('jsonld'),t.get('india'),t.get('err')) for t in r["tests"]],flush=True)
import os; os.makedirs('texts',exist_ok=True); json.dump(out,open('texts/src.json','w'),indent=1)
