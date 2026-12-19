"""Find Indian employers' websites in the Web Data Commons JobPosting data set.

Web Data Commons (University of Mannheim) extracts the schema.org data that
websites publish for search engines from the Common Crawl, and offers one
download per class. The JobPosting download lists millions of job pages with
their address. This keeps the websites whose jobs are in an Indian district,
leaves out the big job portals, and writes wdc_hosts.json. employers.py then
visits those websites like the ones found on the map, and collector.py reads
their live job data every day.

Runs once a month: the data set itself is renewed about once a year.
"""
import collections
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

import collector as c

RELEASES = ["2026-12", "2025-12", "2024-12", "2023-12"]
STATS = "https://webdatacommons.org/structureddata/{}/stats/schema_org_subsets.html"
PORTALS = re.compile(r"naukri|indeed|shine\.com|timesjobs|monster|foundit|glassdoor|linkedin|apna\.co|workindia|freshersworld|quikr|olx|jobhai|internshala|instahyre|iimjobs|hirist|cutshort|wellfound|angel\.co|ziprecruiter|jooble|adzuna|careerjet|simplyhired|talent\.com|jobrapido|google|facebook|sarkari|recruitment\.guru|freejobalert|jagranjosh|careerpower|testbook|adda247|jobsora|whatjobs|jora|neuvoo|bebee|jobted|placementindia|clickindia|click\.in|sulekha|justdial|indiamart|govtjob|employmentnews|rojgar|vacancy|jobsalert|jobs?portal|hiringalert|jobskar|kalvi|tnjob|qatar|dubai|gulf", re.I)
SIGNS = re.compile(rb"schema\.org/(?:addressLocality|addressRegion|addressCountry|postalCode)>")
QUAD = re.compile(r'^\S+ <https?://schema\.org/(\w+)> ("(?:[^"\\]|\\.)*"(?:@[\w-]+|\^\^<[^>]*>)?|<[^>]*>|_:\S+) <([^>]+)>\s+\.\s*$')
FAILED = []
LOOK = {"lines": 0, "parsed": 0, "samples": [], "countries": collections.Counter()}  # what the files hold, printed at the end
INDIA = {"in", "ind", "india", "bharat", "भारत", "இந்தியா"}


LISTING = re.compile(r"jobs?|careers?|recruit|vacanc|hiring|exam|govt|government|naukri|rozgar|placement|employ|workers?|talent|staffing|manpower|teacherpost|tuition|abroad|freshers?|sarkari|result|admit|walkin|walk-in|openings?|hire", re.I)


ATS = re.compile(r"\.(?:myworkdayjobs|icims|freshteam|jobs2web|theresumator|softgarden|trakstar|zohorecruit|darwinbox|smartrecruiters|workable|recruitee|successfactors|taleo|oraclecloud|ultipro|jobvite|bamboohr|teamtailor|personio|ttcportals|greenhouse|lever|ashbyhq|breezy|keka|hirist)\.", re.I)


def portal(host):
    """Job portals and job blogs, not employers. careers.honeywell.com is an employer; nanbanjobs.com is not."""
    parts = host.split(".")
    name = parts[-3] if len(parts) > 2 and parts[-2] in ("co", "com", "org", "net", "ac", "gov", "edu") and len(parts[-1]) == 2 else parts[-2] if len(parts) > 1 else host
    if ATS.search(host):  # a company's own page on a hiring system it uses
        return False
    return bool(PORTALS.search(host) or LISTING.search(name))


def get(url, timeout=60):
    req = urllib.request.Request(url, headers={"User-Agent": c.AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def files(cls="JobPosting"):
    """The download files of one schema.org class, from the newest release that has them."""
    for rel in RELEASES:
        try:
            page = get(STATS.format(rel))
        except Exception as e:
            print(f"  {rel}: {type(e).__name__}")
            continue
        links = [urllib.parse.urljoin(STATS.format(rel), h) for h in re.findall(r"""href=["']([^"']+)["']""", page)]
        mine = [u for u in links if re.search(r"/classspecific/" + cls + r"(?:/|$|\.)", u) and not re.search(r"sample|lookup|stats|\.csv", u, re.I)]
        out = []
        for u in mine:
            if u.endswith(".gz"):
                out.append(u)
                continue
            if not re.search(r"\.(?:txt|list|html?)$", u) and not u.endswith("/"):
                u += "/"  # a folder: its file names are relative to it
            try:  # a folder or a list of files
                body = get(u)
            except Exception:
                continue
            out += [urllib.parse.urljoin(u, h) for h in re.findall(r"""href=["']([^"'?]+\.gz)["']""", body)]
            out += [x.strip() for x in body.splitlines() if x.strip().startswith("http") and x.strip().endswith(".gz")]
        out = sorted(set(out))
        print(f"  {rel}: {len(out)} {cls} files, such as {out[:2]}")
        if out:
            return rel, out
    return "", []


def literal(v):
    if v.startswith('"'):
        v = v[1:v.rindex('"')]
        try:
            v = json.loads('"' + v + '"')
        except Exception:
            v = v.replace('\\"', '"')
    elif v.startswith("<"):
        v = v[1:-1].rsplit("/", 1)[-1]
    else:
        return ""
    return re.sub(r"\s+", " ", v).strip()[:120]


# places: district names and other names for them, and city names
NAMES = {}
for st, ds in c.DISTRICTS.items():
    for d in ds:
        NAMES.setdefault(d.lower(), (st, d))
for city, (d, st) in c.CITIES.items():
    NAMES.setdefault(city.lower(), (st, d))
for town, (d, st) in c.TOWNS.items():
    NAMES.setdefault(town, (st, d))
STATE_NAMES = {s.lower(): s for s in c.STATES}
STATE_NAMES.update({"tn": "Tamil Nadu", "tamilnadu": "Tamil Nadu", "kerela": "Kerala", "orissa": "Odisha", "pondicherry": "Puducherry", "new delhi": "Delhi", "nct of delhi": "Delhi", "bengaluru": "Karnataka", "bangalore": "Karnataka", "ka": "Karnataka", "mh": "Maharashtra", "up": "Uttar Pradesh", "ap": "Andhra Pradesh", "ts": "Telangana", "tg": "Telangana"})


def place(f):
    """(state, district or '') for one job page, or None if it is not in India."""
    country = f.get("addressCountry", "").lower()
    pin = re.fullmatch(r"[1-8]\d{2}\s?\d{3}", f.get("postalCode", "").strip())
    words = [f.get("addressLocality", ""), f.get("addressRegion", "")]
    state = next((STATE_NAMES[w.lower().strip(" .")] for w in words[::-1] if w.lower().strip(" .") in STATE_NAMES), "")
    hit = None
    for w in words:
        for part in re.split(r",|/|\s-\s", w):
            p = part.lower().strip(" .")
            if p in NAMES and (not state or NAMES[p][0] == state):
                hit = NAMES[p]
                break
        if hit:
            break
    if country and country not in INDIA:
        return None
    if not country and not pin:
        return None
    if hit:
        return hit
    return (state, "") if state else None


def read_file(url):
    """Job pages in India from one file: {host: [pages, Counter of places, sample pages]}."""
    hosts, page, fields = {}, None, {}

    def finish():
        if page and fields:
            p = place(fields)
            if p:
                host = urllib.parse.urlsplit(page).netloc.lower().removeprefix("www.")
                h = hosts.setdefault(host, [0, collections.Counter(), []])
                h[0] += 1
                h[1][p] += 1
                if len(h[2]) < 3:
                    h[2].append(page)

    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "part.gz")
        for attempt in range(4):
            try:  # download first, one file at a time: the server refuses many downloads at once
                subprocess.run(["curl", "-sSfL", "--retry", "6", "--retry-delay", "60", "--retry-all-errors", "-A", "Mozilla/5.0 (compatible; " + c.AGENT + ")", "-o", path, url], check=True, timeout=3600)
                subprocess.run(["gzip", "-t", path], check=True, timeout=1800)
                break
            except Exception as e:
                print(f"  {url.rsplit('/', 1)[-1]}: {e}; waiting and trying again")
                time.sleep(120 * (attempt + 1))
        else:
            FAILED.append(url)
            return {}
        pipe = subprocess.Popen(f"gzip -dc '{path}' | LC_ALL=C grep -aE 'schema\\.org/(addressLocality|addressRegion|addressCountry|postalCode)>'", shell=True, stdout=subprocess.PIPE)
        for raw in pipe.stdout:
            line = raw.decode("utf-8", "replace")
            LOOK["lines"] += 1
            if len(LOOK["samples"]) < 6:
                LOOK["samples"].append(line[:300])
            m = QUAD.match(line)
            if not m:
                continue
            LOOK["parsed"] += 1
            key, value, graph = m.groups()
            if key == "addressCountry":
                LOOK["countries"][literal(value)[:20]] += 1
            if graph != page:
                finish()
                page, fields = graph, {}
            fields.setdefault(key, literal(value))
        finish()
        pipe.wait()
    return hosts


# businesses of every kind, to find local employers by town and district: class -> what to call them
BUSINESSES = {"Hospital": "Hospital or clinic", "School": "School", "EducationalOrganization": "College", "Restaurant": "Hotel or restaurant", "Hotel": "Hotel or restaurant", "LocalBusiness": "Business"}
DIRECTORY = re.compile(r"directory|listing|yellow|pages|business(?:list|finder)|find|near ?me|local|city|guide|reviews?|top ?10|best|compare|deals|booking|trip|travel|zomato|swiggy|practo|lybrate|credihealth|justdial|sulekha|indiamart|tradeindia|exportersindia|magicbricks|99acres|housing|nobroker|oyo|goibibo|makemytrip|cleartrip|yatra|agoda|airbnb|expedia|hotels?\.com|shiksha|collegedunia|careers360|getmyuni|edustoke|uniapply|schoolmykids|yellowslate", re.I)


def gather(cls, began):
    """Hosts in India for one class: {host: [pages, Counter of places, sample pages]}, or None if it failed."""
    rel, todo = files(cls)
    if not todo:
        return rel, None
    if os.environ.get("EK_WDC_FILES"):
        todo = todo[: int(os.environ["EK_WDC_FILES"])]
    FAILED.clear()
    hosts = {}
    for i, url in enumerate(todo, 1):  # one file at a time: the server refuses many downloads at once
        for h, (n, places, pages) in read_file(url).items():
            a = hosts.setdefault(h, [0, collections.Counter(), []])
            a[0] += n
            a[1].update(places)
            a[2] = (a[2] + pages)[:3]
        if i % 10 == 0 or i == len(todo):
            print(f"  {cls}: read {i} of {len(todo)} files, {len(hosts)} websites in India, {time.time() - began:.0f}s")
    if len(set(FAILED)) > len(todo) // 2:
        print(f"  {cls}: {len(set(FAILED))} of {len(todo)} files could not be downloaded")
        return rel, None
    return rel, hosts


def main():
    began = time.time()
    try:
        old = json.load(open(os.path.join(c.HERE, "wdc_hosts.json")))
    except Exception:
        old = {}
    rel, hosts = gather("JobPosting", began)
    print(f"Lines with an address: {LOOK['lines']}, understood: {LOOK['parsed']}. Countries: {LOOK['countries'].most_common(12)}")
    out, portals = {}, 0
    for h, (n, places, pages) in (hosts or {}).items():
        districts = {p for p in places if p[1]}
        if portal(h) or len(districts) > 40 or n > 3000:
            portals += 1
            continue
        (st, _), _ = places.most_common(1)[0]
        if st not in c.DISTRICTS:
            continue
        ds = [d for (s, d), _ in places.most_common() if s == st and d][:8]
        out[h] = {"s": st, "d": ds, "n": n, "u": pages}
    if hosts:
        print(f"Web Data Commons {rel}: {len(out)} employer websites with jobs in India (left out {portals} job portals). {sum(bool(v['d']) for v in out.values())} have a district.")
    else:
        out = old.get("hosts", {})
        print("Job websites: keeping the old list.")
    firms, done = {}, []
    for cls, kind in BUSINESSES.items():
        _, got = gather(cls, began)
        if got is None:
            continue
        done.append(cls)
        for h, (n, places, pages) in got.items():
            districts = {p for p in places if p[1]}
            if not districts or len(districts) > 3 or portal(h) or DIRECTORY.search(h) or h in out:
                continue  # one business is in one or a few districts; more means a directory or a chain's store finder
            (st, d), _ = max(((p, k) for p, k in places.items() if p[1]), key=lambda x: x[1])
            if st in c.DISTRICTS and (h not in firms or kind != "Business"):
                firms[h] = {"s": st, "d": [x for (s, x) in districts if s == st][:3], "k": kind}
    if not done:
        firms = old.get("firms", {})
        print("Businesses: keeping the old list.")
    if not out and not firms:
        print("Nothing found; keeping the old file.")
        return 1
    json.dump({"release": rel, "made": c.NOW.date().isoformat(), "hosts": dict(sorted(out.items())), "firms": dict(sorted(firms.items()))},
              open(os.path.join(c.HERE, "wdc_hosts.json"), "w"), ensure_ascii=False, separators=(",", ":"))
    by = collections.Counter(v["s"] for v in firms.values())
    kk = sum("Kanyakumari" in v["d"] for v in firms.values())
    print(f"Businesses with a website in one district: {len(firms)} ({', '.join(done)}). Kanyakumari: {kk}. Top states: {by.most_common(8)}. {time.time() - began:.0f}s")


if __name__ == "__main__":
    sys.exit(main())
