import json,re,html,collector as c,os
Z="siscojobs.zohorecruit.com jgc.zohorecruit.in rootsindia.zohorecruit.in chennaijobstoday.zohorecruit.in 2coms.zohorecruit.in cessnalifeline.zohorecruit.in yrgcare.zohorecruit.in rightadvisors.zohorecruit.in".split()
os.makedirs('texts',exist_ok=True)
def show(h,u):
    try:
        ok=c.allowed(u); b=c.quick_get(u).decode('utf-8','replace') if ok else ''
    except Exception as e: print(h,u,repr(e)[:100]); return ''
    print('==',u,ok,len(b)); return b
for h in Z:
    b=show(h,f"https://{h}/jobs/Careers")
    for pat in(r'<input[^>]*id="jobs"[^>]*>',r"<input[^>]*id='jobs'[^>]*>"):
        for m in re.finditer(pat,b,re.S): print('INPUT',len(m.group(0)),html.unescape(m.group(0))[:900])
    i=b.find('Posting_Title'); print('CTX',i,b.count('Posting_Title'),b[max(0,i-300):i+500].replace('\n',' '))
    open('texts/'+h+'.html','w').write(b[:3000000] if h in Z[:2] else '')
for h in("bondada","ihl","cleanmax"):
    b=show(h,f"https://{h}.keka.com/careers/"); open('texts/keka-'+h+'.html','w').write(b[:400000]); print(b[:1500].replace('\n',' ')); print(re.findall(r'(?:src|href)="([^"]+)"',b)[:30]); print(re.findall(r'[\w/.-]*api/[\w/.-]+',b)[:20])
