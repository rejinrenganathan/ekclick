import time,json,os,re,subprocess,hashlib,tempfile,collector as c
from concurrent.futures import ThreadPoolExecutor
os.makedirs('texts',exist_ok=True)
J=[j for j in json.load(open('jobs.json'))['jobs'] if j['source'].startswith('district/') and j['places'][0][0]=='Tamil Nadu']
ok={}
os.environ['OMP_THREAD_LIMIT']='1'
T0=time.time()
def sh(*a,t=90): return subprocess.run(a,capture_output=True,timeout=t).stdout.decode('utf-8','replace')
def one(j):
    u=j['url'];r={'title':j['title'],'place':j['location'],'url':u,'last':j['last']}
    if time.time()-T0>780: r['err']='time';return r
    try:
        host=u.split('/')[2]
        if host not in ok: ok[host]=c.allowed(u)
        if not ok[host]: r['err']='robots';return r
        d=c.quick_get(u); r['size']=len(d)
        if d[:4]!=b'%PDF': r['err']='not pdf '+repr(d[:20]);return r
        with tempfile.TemporaryDirectory() as T:
            p=T+'/a.pdf';open(p,'wb').write(d)
            r['pages']=sh('pdfinfo',p).split('Pages:')[-1].split()[0]
            t=sh('pdftotext','-layout','-l','6',p);r['textlen']=len(t.strip())
            sh('pdftoppm','-r','170','-gray','-l','3','-png',p,T+'/i')
            o=''.join(sh('tesseract',T+'/'+f,'-','-l','tam+eng','--psm','4') for f in sorted(os.listdir(T)) if f.endswith('.png'))
        r['text']=t[:9000];r['ocr']=o[:9000]
    except Exception as e: r['err']=repr(e)[:150]
    return r
with ThreadPoolExecutor(4) as p: R=list(p.map(one,J))
json.dump(R,open('texts/all.json','w'),ensure_ascii=False,indent=1)
