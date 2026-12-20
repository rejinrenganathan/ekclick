"""EkClick job collector.

1. Finds company job boards by itself, using the free Common Crawl web index.
2. Reads their public feeds (Greenhouse, Lever, Ashby), any career page you add
   to companies.json, government feeds, and the recruitment notices on the
   official websites of India's districts (districts.json).
3. Writes the jobs in India to jobs.json and remembers the boards in boards.json.

Boards with jobs in India are read on every run. The rest are checked in turns,
as many as fit in the time limit. Needs only Python 3.9+. It stores facts (title,
place, date) and the link to the official page, not the full job text.
"""
import html, json, os, re, sys, time, urllib.error, urllib.parse, urllib.request, urllib.robotparser
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

HERE = os.path.dirname(os.path.abspath(__file__))
NOW = datetime.now(timezone.utc)
KEEP_IF_SOURCE_FAILS_DAYS = 3
MINUTES = float(os.environ.get("EK_MINUTES", 25))  # time limit for checking boards
DISTRICT_MINUTES = 16
FIND_EVERY_DAYS = 7      # how often to look for new companies
AGENT = "EkClickJobCollector/1.0"

# city in the job post -> (district, state)
CITIES = {}
for line in """
bengaluru,bangalore,blr|Bengaluru Urban|Karnataka
mysuru,mysore|Mysuru|Karnataka
mangaluru,mangalore|Dakshina Kannada|Karnataka
hubballi,hubli|Dharwad|Karnataka
chennai|Chennai|Tamil Nadu
coimbatore|Coimbatore|Tamil Nadu
madurai|Madurai|Tamil Nadu
tiruchirappalli,trichy|Tiruchirappalli|Tamil Nadu
salem|Salem|Tamil Nadu
hosur|Krishnagiri|Tamil Nadu
mumbai|Mumbai|Maharashtra
navi mumbai,thane|Thane|Maharashtra
pune|Pune|Maharashtra
nagpur|Nagpur|Maharashtra
nashik|Nashik|Maharashtra
hyderabad|Hyderabad|Telangana
warangal|Warangal|Telangana
visakhapatnam,vizag|Visakhapatnam|Andhra Pradesh
vijayawada|NTR|Andhra Pradesh
tirupati|Tirupati|Andhra Pradesh
new delhi,delhi|Delhi|Delhi
gurugram,gurgaon|Gurugram|Haryana
faridabad|Faridabad|Haryana
noida,greater noida|Gautam Buddha Nagar|Uttar Pradesh
ghaziabad|Ghaziabad|Uttar Pradesh
lucknow|Lucknow|Uttar Pradesh
kanpur|Kanpur Nagar|Uttar Pradesh
varanasi|Varanasi|Uttar Pradesh
agra|Agra|Uttar Pradesh
kolkata,calcutta|Kolkata|West Bengal
siliguri|Darjeeling|West Bengal
ahmedabad|Ahmedabad|Gujarat
surat|Surat|Gujarat
vadodara,baroda|Vadodara|Gujarat
rajkot|Rajkot|Gujarat
gandhinagar|Gandhinagar|Gujarat
jaipur|Jaipur|Rajasthan
jodhpur|Jodhpur|Rajasthan
udaipur|Udaipur|Rajasthan
kochi,cochin,ernakulam|Ernakulam|Kerala
thiruvananthapuram,trivandrum|Thiruvananthapuram|Kerala
kozhikode,calicut|Kozhikode|Kerala
indore|Indore|Madhya Pradesh
bhopal|Bhopal|Madhya Pradesh
raipur|Raipur|Chhattisgarh
bhubaneswar|Khordha|Odisha
patna|Patna|Bihar
ranchi|Ranchi|Jharkhand
jamshedpur|East Singhbhum|Jharkhand
guwahati|Kamrup Metropolitan|Assam
chandigarh|Chandigarh|Chandigarh
mohali|Sahibzada Ajit Singh Nagar|Punjab
ludhiana|Ludhiana|Punjab
amritsar|Amritsar|Punjab
dehradun|Dehradun|Uttarakhand
panaji|North Goa|Goa
avadi,ambattur,thiruttani,tiruttani,poonamallee|Tiruvallur|Tamil Nadu
sriperumbudur,padappai,oragadam,kanchipuram|Kancheepuram|Tamil Nadu
tambaram,guduvanchery,mahindra city,maraimalai nagar|Chengalpattu|Tamil Nadu
kumbakonam|Thanjavur|Tamil Nadu
karaikudi|Sivaganga|Tamil Nadu
pollachi,mettupalayam|Coimbatore|Tamil Nadu
sivakasi,rajapalayam|Virudhunagar|Tamil Nadu
kovilpatti|Thoothukudi|Tamil Nadu
palani,oddanchatram|Dindigul|Tamil Nadu
gobichettipalayam,perundurai|Erode|Tamil Nadu
thanjavur,tanjore|Thanjavur|Tamil Nadu
tirupur,tiruppur|Tiruppur|Tamil Nadu
ambur,vaniyambadi|Tirupathur|Tamil Nadu
nagercoil,marthandam,colachel,thuckalay,kanyakumari,kanniyakumari|Kanyakumari|Tamil Nadu
ootacamund,ooty,nilgiris|Nilgiris|Tamil Nadu
tuticorin|Thoothukudi|Tamil Nadu
srinagar|Srinagar|Jammu and Kashmir
puducherry,pondicherry|Puducherry|Puducherry
""".strip().splitlines():
    names, district, state = line.split("|")
    for n in names.split(","):
        CITIES[n] = (district, state)
try:
    with open(os.path.join(HERE, "districts.json"), encoding="utf-8") as _f:
        DISTRICTS = {st: [n.strip().partition("=")[0] for n in names.split(",")] for st, names in json.load(_f).items()}
except OSError:
    DISTRICTS = {}
STATES = sorted({s for _, s in CITIES.values()} | set(DISTRICTS) | {"Himachal Pradesh", "Manipur", "Meghalaya", "Mizoram", "Nagaland", "Sikkim", "Tripura", "Arunachal Pradesh", "Ladakh"})
# towns and main areas of a district (towns.json): matched when the post also says India, the state or the district
TOWNS = {}
try:
    with open(os.path.join(HERE, "towns.json"), encoding="utf-8") as _f:
        for _st, _ds in json.load(_f).items():
            for _d, _v in (_ds.items() if isinstance(_ds, dict) else []):
                for _n in _v.get("en", []) + [x.lower() for x in _v.get("show", [])]:
                    TOWNS.setdefault(_n.lower(), set()).add((_d, _st))
    TOWNS = {n: next(iter(v)) for n, v in TOWNS.items() if len(v) == 1}  # a name in two districts tells us nothing
except OSError:
    pass


def towns_in(loc):
    words = re.findall(r"[a-z]+", loc.lower())
    grams = {" ".join(words[i:i + k]) for k in (1, 2, 3) for i in range(len(words) - k + 1)}
    return [TOWNS[g] for g in grams if g in TOWNS]


_count = {}
for _st, _l in DISTRICTS.items():
    for _d in _l:
        _count.setdefault(_d.lower(), []).append((_st, _d))
DISTRICT_STATE = {d: v[0] for d, v in _count.items() if len(v) == 1 and len(d) > 4}  # names used in one state only
NEEDS_INDIA = {"salem", "hyderabad", "delhi"}  # also names of places in other countries

CATEGORIES = [  # first match wins
    ("Police, defence and security", r"police|constable|sub-?inspector|home guard|army|navy|air ?force|fire ?(?:man|men|service)|jail|prison|security (?:guard|officer|supervisor)|watchm[ae]n|ex-?servicem[ae]n"),
    ("Religious and trust posts", r"pastor|church|parish|bible|christian|ministry|priests?|archakas?|poojari|pujari|temple|devaswom|mosque|imam|madrasa|muezzin|dargah|gurudwara"),
    ("Beauty and salon", r"beautician|beauty|salon|spa therapist|makeup|make-up|hair ?dresser|hair stylist|barber|nail (?:artist|technician)|cosmetolog\w*|mehendi"),
    ("Doctors, nurses and health", r"nurse|nursing|doctor|medical|\w+ologists?|technologists?|radiolog\w*|sonographer|mammograph\w*|dialysis|cardiac|cardiolog\w*|allergist|optometr\w*|x-?ray|ecg|phlebotom\w*|ot technician|healthcare|surgical|lab technologist|pharmacist|pharmacy|pharma|physician|surgeon|anm|radiographer|audiologist|physiotherap(?:y|ist)|paramedic|dental|dentist|health (?:visitor|worker|inspector|society|mission|officer)|siddha|ayush|hospital|nhm|clinical|therapist|asha workers?|lab(?:oratory)? (?:technician|assistant)"),
    ("Teaching and training", r"teachers?|teaching|prt|academic co-?ordinator|principal(?= (?:at|in|for)\b)|(?<=for )principal|lecturer|professor|tutor|faculty|educator|school|instructor|trainer|tgt|pgt"),
    ("Drivers and delivery", r"drivers?|delivery (?:partner|executive|associate|boy)|rider|courier|chauffeur"),
    ("Fishing, ships and marine", r"fisher(?:y|ies|man|men)|fishing|marine|seafarers?|seam[ae]n|deck (?:cadet|hand|officer)|vessel|ship(?:yard)?|boat|offshore|port (?:operator|officer)|seafood|aquaculture"),
    ("Rubber and plantation", r"rubber|plantation|tappers?|tapping|cashew|coconut|tea (?:estate|garden)|coffee estate|spices"),
    ("Tailoring and garments", r"tailor\w*|garments?|stitch\w*|sewing|textiles?|weav\w*|embroider\w*|knitting|fabric|apparel"),
    ("Mechanic and automobile", r"mechanic|automobile|auto ?mobile|two[- ]wheeler|four[- ]wheeler|car (?:wash|service|detailing)|denting|tyre|workshop|service advisor|vehicle|truck|motor"),
    ("Electrician, ITI and trades", r"electrician|plumber|fitter|welder|carpenter|machinist|turner|painter|iti|lineman|wireman|hvac|technicians?|foreman|scaffold\w*|rigger|ndt|instrument|draftsman|draughtsman|mason|operators?|hse|safety officer|inspector|qc|transmission line|tower erection"),
    ("Hotel, kitchen and travel", r"cook|chef|kitchen|hotel|waiter|steward|housekeeping|barista|restaurant|hospitality|travel|tour"),
    ("Helpers and cleaning", r"helpers?|cleaner|sweeper|sanitary|attenders?|attendants?|peon|multi ?-?purpose (?:helper|worker|staff)|mts|labour(?:er)?|gardener|kotwals?|caretaker"),
    ("Village and welfare posts", r"panchayat|village|anganwadi|block co-?ordinator|counsell?ors?|case worker|social workers?|protection (?:officer|unit|office)|support persons?|child helpline|one stop cent(?:er|re)|livelihoods?|juvenile"),
    ("Real estate and property", r"real estate|property|properties|leasing|realtor|broker"),
    ("Translation and languages", r"translat\w*|interpreters?|linguist\w*|subject matter expert|(?:english|tamil|hindi|arabic|telugu|bengali|marathi|malayalam|kannada|french|german|japanese) (?:language|speaker|expert|specialist|reviewer|annotator|writer)"),
    ("Law", r"advocates?|lawyer|legal|counsel|law officers?|paralegal"),
    ("Office and data entry", r"data entry|typist|clerk|steno(?:grapher)?|office assistant|office admin(?:istrator)?|receptionist|front (?:desk|office)|executive assistant|administrative|secretary|back office|record keeper"),
    ("Construction and civil", r"civil (?:engineer\w*|works?)|engineer \(civil\)|site engineer|construction|surveyor|quantity survey|overseer|draughtsman|autocad|road safety"),
    ("Electrical and mechanical engineering", r"engineer \((?:electrical|mechanical)\)|(?:electrical|mechanical|electronics) engineer\w*"),
    ("Factory and production", r"production|manufacturing|factory|plant|machine operator|assembly|quality (?:inspector|control)|mechanical|electrical engineer|maintenance|industrial|automotive|process engineer"),
    ("Farming, animals and environment", r"agricultur\w*|farm(?:er|ing)?|horticultur\w*|veterinary|fisheries|forest|dairy|krishi|environment(?:al)?|sustainability"),
    ("Banking and insurance", r"bank(?:ing)?|traders?|quantitative (?:trader|researcher|analyst)|insurance|loans?|lending|credit|collections?|underwrit\w*|branch (?:manager|relationship)|relationship manager|actuar\w*"),
    ("Internships and trainees", r"intern|internship|trainee|apprentice(?:ship)?"),
    ("Data and AI", r"data|machine learning|ml|ai|analytics|analyst|scientist|bi"),
    ("Design and media", r"design|designer|ux|ui|creative|video|photograph\w*|animat\w*|journalist|editor|content|writer|copywriter"),
    ("IT and software", r"software|developer|engineer|engineering|sre|devops|frontend|backend|full ?stack|android|ios|qa|sdet|security|architect|technical|technology|it|cloud|programmer|computer|sap|oracle|java|python|salesforce|network|system administrator|sysadmin"),
    ("Product and projects", r"product|program|project|scrum"),
    ("Customer support and calls", r"support|customer|service desk|helpdesk|call cent(?:er|re)|tele ?callers?|bpo|voice process"),
    ("Sales and marketing", r"sales|account (?:executive|manager|director)|marketing|growth|brand|business development|partnerships?|seo|social media|merchandis\w*|field executives?"),
    ("Shops and retail", r"store|retail|cashier|shop|showroom|category"),
    ("Accounts and finance", r"finance|financial|accounts?|accounting|accountant|audit|auditor|tax|payroll|treasury|compliance|risk"),
    ("HR and hiring", r"hr|human resources|people|recruiter|recruiting|recruitment executive|talent"),
    ("Warehouse and logistics", r"supply|logistics|warehouse|inventory|procurement|fulfil+ment|shipping|fleet"),
    ("Managers and operations", r"operations?|manager|lead|associate|director|head|supervisor|coordinator|chief|gm|consultant|specialist|expert|executive|officer|administrator|admin|assistant|strategist|researcher|controller|analyst"),
]


def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": AGENT, "Accept": "*/*"})
    for attempt in (1, 2):
        try:
            with urllib.request.urlopen(req, timeout=40) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code < 500 or attempt == 2:
                raise
        except (urllib.error.URLError, TimeoutError):
            if attempt == 2:
                raise
        time.sleep(3)


def word(pattern, text):
    return re.search(r"(?<![a-z])(?:" + pattern + r")(?![a-z])", text, re.I)


def plain(s):
    s = html.unescape(s or "")
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s))).strip()


def places_in(location, known_india=False):
    """Return (is it in India, [[state, district], ...])."""
    found, loc = [], location or ""
    india = known_india or bool(word("india", loc))
    for city, (district, state) in CITIES.items():
        if word(re.escape(city), loc) and (india or city not in NEEDS_INDIA or word(re.escape(state), loc) and state.lower() != city):
            if city == "mumbai" and not word(r"(?<!navi )mumbai", loc):
                continue
            if [state, district] not in found:
                found.append([state, district])
    for district, state in towns_in(loc):
        if (india or word(re.escape(state), loc) or word(re.escape(district), loc) or word("tamilnadu|tn", loc)) and [state, district] not in found:
            found.append([state, district])
    for state in STATES:
        if word(re.escape(state), loc) and (india or state != "Delhi") and not any(p[0] == state for p in found):
            named = [d for d in DISTRICTS.get(state, []) if word(re.escape(d), loc)]  # such as "Sonipat, Haryana"
            found += [[state, d] for d in named] or [[state, ""]]
    if india and not found:
        found = [list(DISTRICT_STATE[d]) for d in DISTRICT_STATE if word(re.escape(d), loc)]
    return india or bool(found), found


def category(title):
    for name, pattern in CATEGORIES:
        if word(pattern, title):
            return name
    return "Other"


def experience(text):
    """Smallest 'N years' asked for in the job text, or None if not stated."""
    t = plain(text)
    hits = re.findall(r"(?<![\d.])(\d{1,2})\s*(?:\+|(?:-|–|to)\s*\d{1,2}\+?)?\s*(?:years|yrs)(?=[^.;]{0,60}experience)", t, re.I)
    hits += re.findall(r"experience[^.;\d]{0,40}(\d{1,2})\s*(?:\+|(?:-|–|to)\s*\d{1,2}\+?)?\s*(?:years|yrs)", t, re.I)
    nums = [int(h) for h in hits if int(h) <= 25]
    return min(nums) if nums else None


def day(value):
    if not value:
        return ""
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value / 1000, timezone.utc).date().isoformat()
    return str(value)[:10]


def make(source, jid, title, company, location, url, date, text="", mode="", pay="", known_india=False, kind="Company"):
    india, places = places_in(location, known_india)
    title = plain(title)
    if not mode and word("remote", location + " " + title):
        mode = "Remote"
    return {"id": f"{source}:{jid}", "source": source, "kind": kind, "title": title, "company": company, "location": plain(location),
            "india": india, "places": places, "category": category(title), "mode": mode, "years": experience(text),
            "pay": plain(pay), "date": date, "url": url}


def pretty(name):
    return {"cred": "CRED", "phonepe": "PhonePe", "mongodb": "MongoDB", "gitlab": "GitLab", "sensortower": "Sensor Tower"}.get(name, name.replace("-", " ").title())


def greenhouse(name):
    data = json.loads(get(f"https://boards-api.greenhouse.io/v1/boards/{urllib.parse.quote(name)}/jobs?content=true"))
    for j in data["jobs"]:
        yield make("greenhouse/" + name, j["id"], j["title"], j.get("company_name") or pretty(name), (j.get("location") or {}).get("name") or "",
                   j["absolute_url"], day(j.get("first_published") or j.get("updated_at")), j.get("content"))


def lever(name):
    for j in json.loads(get(f"https://api.lever.co/v0/postings/{urllib.parse.quote(name)}?mode=json")):
        c, s = j.get("categories") or {}, j.get("salaryRange") or {}
        loc = " / ".join(c.get("allLocations") or [c.get("location") or ""])
        text = " ".join([j.get("descriptionPlain") or ""] + [l.get("content") or "" for l in j.get("lists") or []])
        pay = f"{s.get('currency', '')} {s['min']:,} to {s['max']:,}" if s.get("min") and s.get("max") else ""
        yield make("lever/" + name, j["id"], j["text"], pretty(name), loc, j["hostedUrl"], day(j.get("createdAt")), text,
                   {"onsite": "On site", "hybrid": "Hybrid", "remote": "Remote"}.get(j.get("workplaceType"), ""), pay, j.get("country") == "IN")


def ashby(name):
    data = json.loads(get(f"https://api.ashbyhq.com/posting-api/job-board/{urllib.parse.quote(name)}?includeCompensation=true"))
    for j in data["jobs"]:
        if j.get("isListed") is False:
            continue
        locs = [j] + (j.get("secondaryLocations") or [])
        parts, india = [], False
        for l in locs:
            a = (l.get("address") or {}).get("postalAddress") or l.get("address") or {}
            india = india or a.get("addressCountry") in ("India", "IN")
            parts.append(l.get("location") or "")
        yield make("ashby/" + name, j["id"], j["title"], pretty(name), " / ".join(parts), j["jobUrl"], day(j.get("publishedAt")), j.get("descriptionPlain"),
                   {"OnSite": "On site", "Hybrid": "Hybrid", "Remote": "Remote"}.get(j.get("workplaceType"), "Remote" if j.get("isRemote") else ""),
                   (j.get("compensation") or {}).get("compensationTierSummary") or "", india)


SUBJECTS = ["civil engineering", "mechanical engineering", "electrical engineering", "computer science", "computer application", "agriculture", "commerce", "tally", "autocad", "social work", "sociology", "psychology", "counselling", "nursing", "pharmacy", "siddha", "ayurveda", "homoeopathy", "yoga", "naturopathy", "physiotherapy", "lab technician", "dmlt", "optometry", "radiology", "data entry", "typing", "public health", "microbiology", "biotechnology", "law", "library", "tamil", "english", "mathematics", "draughtsman", "surveyor", "iti", "diploma", "driving licence"]


def subjects(text, most=8):
    found = [w for w in SUBJECTS if re.search(r"(?<![a-z])" + w.replace(" ", r"\s+") + r"(?![a-z])", text, re.I)]
    return " ".join(found) if len(found) <= most else ""


ABROAD = {"United Arab Emirates": r"united arab emirates|uae|dubai|abu dhabi|sharjah|ajman", "Saudi Arabia": r"saudi arabia|ksa|riyadh|jeddah|dammam", "Qatar": r"qatar|doha",
          "Kuwait": r"kuwait", "Oman": r"oman|muscat", "Bahrain": r"bahrain|manama", "Singapore": r"singapore", "Malaysia": r"malaysia|kuala lumpur|johor"}


def country_name(c):
    c = plain(c)
    for name, words in ABROAD.items():
        if word(words, c):
            return name
    return "India" if c.upper() == "IN" else c[:40]


def pay_in(text):
    m = re.search(r"(?:salary|ctc|stipend)[^:\n]{0,25}:\s*((?:₹|rs\.?|inr|aed|sar|qar|omr|kwd|bhd|sgd|s\$|myr|rm)?\s?\d[\d,.]*\s?k?(?:\s?(?:-|–|to)\s?(?:₹|rs\.?|inr|aed|sar|qar|omr|kwd|bhd|sgd|s\$|myr|rm)?\s?\d[\d,.]*\s?k?)?\s?(?:aed|sar|qar|omr|kwd|bhd|sgd|lpa|lakhs?)?(?:\s?(?:/|per|a)\s?(?:month|annum|year|day))?)", text, re.I)
    value = m.group(1).strip(" .,") if m else ""
    return value if re.search(r"\d{2}", value) and (re.search(r"[₹$]|rs|inr|aed|sar|qar|omr|kwd|bhd|sgd|myr|rm|lpa|lakh|month|annum|year", value, re.I)) else ""


def zoho(host):
    """Career sites made with Zoho Recruit, which many small Indian employers and agencies use."""
    base = f"https://{host}/jobs/Careers"
    if not allowed(base):
        raise ValueError("the site does not allow tools on this page")
    page = get(base).decode("utf-8", "replace")
    m = re.search(r'<input type="hidden" value="([^"]*)"[^>]{0,40}id="jobs"', page)
    if not m:
        raise ValueError("no open job data found on this page")
    t = re.search(r"<title>(.*?)</title>", page, re.S)
    title = re.sub(r"^(?:jobs|careers) at ", "", plain(t.group(1)) if t else "", flags=re.I).split(" | ")[-1]
    company = NAMES.get(host) or (title if title and not re.fullmatch(r"(?:jobs|careers?|jobs & vacancies|.* careers)", title, re.I) and len(title) < 45 else pretty(host.split(".")[0]))
    oldest = (NOW - timedelta(days=300)).date().isoformat()
    for j in json.loads(html.unescape(m.group(1))):
        opened = day(j.get("Date_Opened"))
        if j.get("Is_Locked") or j.get("Publish") is False or (opened and opened < oldest):
            continue  # filled, hidden or very old
        name, text = plain(j.get("Posting_Title") or j.get("Job_Opening_Name")), plain(j.get("Job_Description"))
        city, state, country = (plain(j.get(k)) for k in ("City", "State", "Country"))
        country = country_name(country or "India")
        link = f"{base}/{j['id']}/{re.sub(r'[^A-Za-z0-9]+', '-', name).strip('-')}"
        home = country == "India"
        loc = ", ".join(x for x in (city, re.sub("tamilnadu", "Tamil Nadu", state, flags=re.I)) if x) or "India"
        job = make("zoho/" + host, j["id"], name, company, loc if home else f"{city}, {country}" if city and city != country else country, link, opened, "",
                   "Remote" if j.get("Remote_Job") else "", plain(j.get("Salary")) or pay_in(text), home, "Company" if home else "Foreign")
        exp = plain(j.get("Work_Experience"))
        n = re.search(r"\d+", exp)
        job["years"] = 0 if word("fresher", exp) else int(n.group()) if n and int(n.group()) < 40 else experience(text)
        job["tags"] = " ".join(x for x in (plain(j.get("Industry")), subjects(text)) if x)
        if not home:
            job.update(india=True, places=[[country, ""]])  # kept for the Foreign tab
        yield job


def rss(feed):
    root = ET.fromstring(get(feed["url"]).strip())
    for item in root.iter("item"):
        title, link = plain(item.findtext("title")), (item.findtext("link") or "").strip()
        low = (title + " " + link).lower()
        if not any(w in low for w in feed.get("must_include", [""])) or any(w in low for w in feed.get("skip", [])):
            continue
        try:
            when = parsedate_to_datetime(item.findtext("pubDate"))
            when = when if when.tzinfo else when.replace(tzinfo=timezone.utc)
        except (TypeError, ValueError):
            when = None
        if when and when < NOW - timedelta(days=feed.get("keep_days", 30)):
            continue
        job = make("rss/" + feed["name"], link or title, title, feed["name"], "All India", link or feed["apply"], when.date().isoformat() if when else "", known_india=True, kind="Government")
        job.update(category="Other government posts", apply=feed.get("apply", ""))
        yield job


FEEDS = {"greenhouse": greenhouse, "lever": lever, "ashby": ashby, "zoho": zoho}
NAMES = {}  # company names for Zoho sites, from companies.json
NOT_COMPANIES = {"embed", "api", "static", "assets", "_next", "robots.txt", "favicon.ico", "sitemap.xml", "v0", "v1", "users", "job", "jobs", "search"}
BOARD_LINK = re.compile(r"""(?:(?:job-)?boards\.greenhouse\.io/embed/job_(?:board|app)(?:/js)?\?(?:[^"'\s]*?&(?:amp;)?)?for=(?P<g1>[\w.-]+)
    |(?:job-)?boards\.greenhouse\.io/(?P<g2>[\w.-]+)|boards-api\.greenhouse\.io/v1/boards/(?P<g3>[\w.-]+)
    |jobs\.lever\.co/(?P<l1>[\w.-]+)|api\.lever\.co/v0/postings/(?P<l2>[\w.-]+)
    |(?P<z1>[\w-]+\.zohorecruit\.(?:in|com|eu))/(?:jobs/careers|careers|recruit)
    |jobs\.ashbyhq\.com/(?P<a1>[\w.%-]+)|api\.ashbyhq\.com/posting-api/job-board/(?P<a2>[\w.%-]+))""", re.X | re.I)


def boards_in(text):
    """Names such as 'lever/cred' for every job board linked in the text."""
    found = set()
    for m in BOARD_LINK.finditer(text):
        key = m.lastgroup
        name = urllib.parse.unquote(m[key]).strip(".")
        if name and name.lower() not in NOT_COMPANIES:
            kind = {"g": "greenhouse", "l": "lever", "a": "ashby", "z": "zoho"}[key[0]]
            found.add(f"{kind}/{name.lower() if kind in ('greenhouse', 'zoho') else name}")
    return found


def patient_get(url, stop_at):
    """The free index is often busy, so wait longer after each refusal."""
    for wait in (15, 30, 60, 120, 0):
        try:
            return get(url)
        except OSError as e:
            if not wait or 400 <= getattr(e, "code", 503) < 500 and e.code != 429 or time.time() + wait > stop_at:
                raise
            time.sleep(wait)


def find_boards(stop_at):
    """Ask Common Crawl which company boards it has seen. Returns (names, finished)."""
    index = json.loads(patient_get("https://index.commoncrawl.org/collinfo.json", stop_at))[0]["cdx-api"]
    found, finished = set(), True
    for host in ("*.zohorecruit.in", "*.zohorecruit.com", "job-boards.greenhouse.io", "boards.greenhouse.io", "jobs.lever.co", "jobs.ashbyhq.com"):
        q = index + "?" + urllib.parse.urlencode({"url": host if host[0] == "*" else host + "/*", "output": "json", "fl": "url"})
        try:
            pages = json.loads(patient_get(q + "&showNumPages=true", stop_at))["pages"]
            for p in range(pages):
                if time.time() > stop_at:
                    return found, False
                found |= boards_in(patient_get(f"{q}&page={p}", stop_at).decode("utf-8", "replace"))
                time.sleep(2)  # one slow request at a time: it is a free public service
        except Exception as e:
            print(f"Could not finish looking through {host}: {e}"[:200])
            finished = False
    return found, finished


def postings(node):
    """Every schema.org JobPosting inside a piece of JSON-LD."""
    if isinstance(node, list):
        for n in node:
            yield from postings(n)
    elif isinstance(node, dict):
        t = node.get("@type")
        if t == "JobPosting" or isinstance(t, list) and "JobPosting" in t:
            yield node
        else:
            for v in node.values():
                if isinstance(v, (dict, list)):
                    yield from postings(v)


def as_list(v):
    return v if isinstance(v, list) else [v] if v else []


def page_jobs(source, page_url, text):
    for block in re.findall(r"<script[^>]*application/ld\+json[^>]*>(.*?)</script>", text, re.S | re.I):
        try:
            data = json.loads(block.strip(), strict=False)
        except ValueError:
            continue
        for p in postings(data):
            if str(p.get("validThrough") or "9999")[:10] < NOW.date().isoformat() or not p.get("title"):
                continue
            locs, india = [], False
            for l in as_list(p.get("jobLocation")):
                a = l.get("address") if isinstance(l, dict) else l
                if isinstance(a, dict):
                    c = a.get("addressCountry")
                    c = c.get("name") if isinstance(c, dict) else c
                    india = india or str(c).lower() in ("india", "in")
                    a = ", ".join(str(a[k]) for k in ("addressLocality", "addressRegion") if a.get(k)) or str(c or "")
                locs.append(str(a or ""))
            for c in as_list(p.get("applicantLocationRequirements")):
                india = india or isinstance(c, dict) and str(c.get("name")).lower() in ("india", "in")
            org = p.get("hiringOrganization")
            org = org.get("name") if isinstance(org, dict) else org
            s = p.get("baseSalary")
            v = s.get("value") if isinstance(s, dict) else None
            pay = f"{s.get('currency', '')} {v['minValue']} to {v['maxValue']} {str(v.get('unitText') or '').lower()}" if isinstance(v, dict) and v.get("minValue") and v.get("maxValue") else ""
            link = urllib.parse.urljoin(page_url, p["url"]) if isinstance(p.get("url"), str) else page_url
            yield make(source, link + "#" + str(p["title"]), p["title"], org or urllib.parse.urlsplit(page_url).hostname, " / ".join(locs), link,
                       day(p.get("datePosted")), str(p.get("description") or ""), "Remote" if p.get("jobLocationType") == "TELECOMMUTE" else "", pay, india)


def career_page(url):
    """Read any company's career page, if it publishes open job data."""
    site = urllib.parse.urlsplit(url)
    robots = urllib.robotparser.RobotFileParser()
    try:
        robots.parse(get(f"{site.scheme}://{site.netloc}/robots.txt").decode("utf-8", "replace").splitlines())
    except urllib.error.HTTPError as e:
        if e.code in (401, 403) or e.code >= 500:
            raise ValueError("the site does not let tools read it")
        robots.parse([])
    if not robots.can_fetch(AGENT, url):
        raise ValueError("the site does not allow tools on this page")
    text = get(url).decode("utf-8", "replace")
    boards = boards_in(text)
    if boards:
        for b in sorted(boards)[:3]:
            kind, name = b.split("/", 1)
            for j in FEEDS[kind](name):
                yield {**j, "source": "page/" + url}
        return
    jobs, links = list(page_jobs("page/" + url, url, text)), []
    for href in re.findall(r"""<a\s[^>]*href=["']([^"'#]+)""", text, re.I):
        link = urllib.parse.urljoin(url, html.unescape(href))
        if urllib.parse.urlsplit(link).netloc == site.netloc and link != url and link not in links and re.search(r"job|career|opening|position|vacanc|requisition", link, re.I) and robots.can_fetch(AGENT, link):
            links.append(link)
    for link in links[:40]:
        time.sleep(1)
        try:
            jobs += page_jobs("page/" + url, link, get(link).decode("utf-8", "replace"))
        except (OSError, ValueError):
            continue
    if not jobs:
        raise ValueError("no open job data found on this page")
    yield from jobs


DATE = re.compile(r"(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})")
NOT_A_VACANCY = r"results?|reschedul\w*|re-?scheduled?|certificate verification|score ?sheets?|model answer|question (?:paper|pattern)|wait ?listed|joining of|appointment letter|edit option|(?:written )?examination (?:date|schedule)|schedule of interview|notice for written examination|regarding written examination|constitution of|representations|petition writers?|amicus curiae|survey commissioner|selected|selection list|shortlist(?:ed)?|hall ticket|admit card|answer key|marks?|merit list|provisional list|cancell?ed|cancellation|postponed|tender|quotation|auction|rejected|eligible (?:list|candidates)|lists?|ineligible|claims?|objections?|seniority|engagement order|appointment order|minutes of|land acquisition|gazette|awards?|nominations?|suspension|stay on|revised schedule|guidance programme|admissions?|document verification|post adjustment|office orders?|order under|regarding joining|joining the post|nivida|pariksha|corrigendum|exam(?:ination)? date|skill test|interview (?:date|schedule)"
NOT_A_VACANCY_HINDI = re.compile("सूची|परिणाम|दावा|आपत्ति|निविदा|निरस्त|स्थगित|चयनित|यादी|निकाल|ତାଲିକା|ଆପତ୍ତି|ଅଯୋଗ୍ୟ|ଫଳାଫଳ|ଚୟନ ହୋଇ|జాబితా|ఫలితాలు|তালিকা|ফলাফল")


def table_rows(text):
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", text, re.S | re.I):
        cells = re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S | re.I)
        if cells:
            links = [html.unescape(h).strip() for h in re.findall(r"""href=["']([^"']+)""", tr, re.I)]
            yield [plain(c) for c in cells], links


def iso(text, month_first=False):
    m = DATE.search(text)
    if not m:
        return ""
    d, mo, y = (int(x) for x in m.groups())
    if month_first:
        d, mo = mo, d
    try:
        return datetime(y, mo, d).date().isoformat()
    except ValueError:
        return ""


NOT_FOR_GOVERNMENT = {"Other", "Real estate and property", "Translation and languages", "Beauty and salon", "Managers and operations", "Product and projects", "Sales and marketing", "HR and hiring", "Shops and retail", "Design and media", "Customer support and calls", "Data and AI", "Factory and production", "Warehouse and logistics"}


def notice(source, title, org, location, places, url, date, last, **extra):
    """One government vacancy notice. 'last' is the last date to apply."""
    kind = category(title + " " + org if source == "notices/listed" else title)
    return {"id": f"{source}:{url}#{title[:60]}", "source": source, "kind": "Government", "title": title, "company": org, "location": location, "india": True,
            "places": places, "category": "Other government posts" if kind in NOT_FOR_GOVERNMENT else kind, "mode": "", "years": None, "pay": "",
            "date": date, "last": last, "url": url, **extra}


def is_open(date, last):
    today = NOW.date()
    return last >= today.isoformat() if last else bool(date) and date >= (today - timedelta(days=30)).isoformat()


def allowed(url):
    """Does the site's robots.txt let tools read this page?"""
    site, robots = urllib.parse.urlsplit(url), urllib.robotparser.RobotFileParser()
    try:
        robots.parse(quick_get(f"{site.scheme}://{site.netloc}/robots.txt").decode("utf-8", "replace").splitlines())
    except urllib.error.HTTPError as e:
        return e.code not in (401, 403) and e.code < 500
    return robots.can_fetch(AGENT, url)


def quick_get(url):
    req = urllib.request.Request(url, headers={"User-Agent": AGENT, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return r.read()


def district_notices(source, state, district, page, text, org=""):
    for cells, links in table_rows(text):
        if cells and re.fullmatch(r"\d{0,4}[.)]?", cells[0]):
            cells = cells[1:]  # serial number column
        dated = [i for i, c in enumerate(cells) if DATE.fullmatch(c)]
        if len(cells) < 3 or not dated or dated[0] == 0:
            continue
        title, more = cells[0], cells[1] if dated[0] > 1 else ""
        if more and more.lower() != title.lower() and len(title) < 60 and len(more) < 160 and title.lower() not in more.lower():
            title = f"{title}: {more}"
        date, last = iso(cells[dated[0]]), iso(cells[dated[1]]) if len(dated) > 1 else ""
        if date and last and (datetime.fromisoformat(last) - datetime.fromisoformat(date)).days > 75:
            last = ""  # this is when the notice leaves the website, not the last date to apply
        if word(NOT_A_VACANCY, title) or NOT_A_VACANCY_HINDI.search(title) or not is_open(date, last):
            continue
        files = [u for u in (urllib.parse.urljoin(page, l) for l in links) if u.startswith("https://")]
        yield notice(source, title[:220], org or f"{district} district administration", f"{district}, {state}", [[state, district]], files[0] if files else page, date, last)


STATE_SITES = {"Andhra Pradesh": "ap.gov.in", "Odisha": "odisha.gov.in", "Rajasthan": "rajasthan.gov.in", "Assam": "assam.gov.in", "Bihar": "bih.nic.in",
               "Telangana": "telangana.gov.in", "Haryana": "haryana.gov.in", "Punjab": "punjab.gov.in", "Delhi": "delhi.gov.in"}


def district_site(job):
    """Read the recruitment page of one district. Returns (known page, jobs)."""
    state, district, slug, known, key = job
    other_states = [s for s in STATES if s != state]
    error = None

    def read_page(page):
        text = quick_get(page).decode("utf-8", "replace")
        head = plain(re.sub(r"<(script|style).*?</\1>", " ", text, flags=re.S | re.I))
        if not word(re.escape(state), head) and any(word(re.escape(s), head) for s in other_states):
            raise ValueError("this site belongs to another state")
        return text

    def finish(page, text):
        for name in telegram_links(text):
            FOUND_TG.setdefault(name, [state, district])
        return page, list(district_notices("district/" + key, state, district, page, text))

    if known:
        return finish(known, read_page(known))
    for end in ([STATE_SITES[state]] if state in STATE_SITES else []) + ["nic.in", "gov.in"]:
        home = f"https://{slug}.{end}/"
        try:
            if not allowed(home + "notice_category/recruitment/"):
                raise ValueError("the site does not allow tools on this page")
        except Exception as e:  # no such site, or it does not answer: try the next address
            error = error or e
            continue
        paths = ("notice_category/recruitment/", "en/notice_category/recruitment/")
        for path in reversed(paths) if state == "Odisha" else paths:  # Odisha pages open in Odia; prefer English
            try:
                return finish(home + path, read_page(home + path))
            except Exception as e:
                error = e
        try:  # otherwise look for a recruitment link on the home page
            text = read_page(home)
            for href in re.findall(r"""href=["']([^"'#]+)""", text, re.I):
                link = urllib.parse.urljoin(home, html.unescape(href))
                if re.search(r"recruit|vacanc", link, re.I) and not re.search(r"\.(pdf|jpe?g|png|docx?)$", link, re.I) and urllib.parse.urlsplit(link).netloc == urllib.parse.urlsplit(home).netloc:
                    return finish(link, read_page(link))
        except Exception as e:
            error = e
    raise error


def court_site(job):
    """Read the recruitment page of one district court (eCourts sites, like kanniyakumari.dcourts.gov.in)."""
    state, district, slug, known, key = job
    page = known or f"https://{slug}.dcourts.gov.in/notice-category/recruitments/"
    if not allowed(page):
        raise ValueError("the site does not allow tools on this page")
    text = quick_get(page).decode("utf-8", "replace")
    if not word(re.escape(district), plain(text)[:20000]) and not word(re.escape(slug), text.lower()[:20000]):
        raise ValueError("this court site is for another district")
    return page, list(district_notices("court/" + key, state, district, page, text, f"{district} District Court"))


FOUND_TG = {}  # Telegram channels linked from government pages this run: name -> [state, district]
TG_LINK = re.compile(r"(?:https?:)?//(?:t\.me|telegram\.me)/(?:s/)?([A-Za-z][A-Za-z0-9_]{4,31})(?![A-Za-z0-9_/])")
TG_JOB = re.compile(r"vacanc|recruit|job ?(?:fair|mela|camp|openings?)|walk-?in|hiring|wanted|required|apply|last date|posts?\b|வேலைவாய்ப்பு|காலிப்பணியிட|காலியிட|பணியிட|தேவை|முகாம்|நேர்காணல்", re.I)
TG_NOT = re.compile(r"exam (?:date|city|schedule)|update out|answer|cut ?off|admit|model (?:exam|test)|mock test|test series|class(?:es)? (?:schedule|on)|syllabus|study (?:material|circle)|answer key|hall ticket|admit card|result|coaching|batch|lecture|faculty|quiz|current affairs|google form.*mark|மாதிரி தேர்வு|பயிற்சி வகுப்பு|தேர்வு முடிவு|இலவச பயிற்சி", re.I)
TG_MONEY = re.compile(r"registration fee|processing fee|deposit|advance payment|pay (?:rs|₹)|கட்டணம் செலுத்த|முன்பணம்", re.I)
TG_DAYS = 21  # posts without a last date are shown this long


def telegram_links(text):
    return {m.group(1) for m in TG_LINK.finditer(text or "") if m.group(1).lower() not in ("share", "joinchat", "addstickers", "iv", "proxy", "socks", "telegram", "durov", "contact")}


def telegram(ch):
    """Job posts in a public Telegram channel, read from its public web page (t.me/s/name)."""
    name, state, district = ch["name"], ch.get("state", ""), ch.get("district", "")
    url = f"https://t.me/s/{name}"
    if not allowed(url):
        raise ValueError("the site does not allow tools on this page")
    page = quick_get(url).decode("utf-8", "replace")
    title = plain((re.search(r'<div class="tgme_channel_info_header_title"[^>]*>(.*?)</div>', page, re.S) or re.search(r"<title>(.*?)</title>", page, re.S) or [None, name])[1])[:80]
    oldest = (NOW - timedelta(days=TG_DAYS)).date().isoformat()
    for block in re.split(r'<div class="tgme_widget_message_wrap', page)[1:]:
        post = re.search(r'data-post="([^"]+)"', block)
        when = re.search(r'<time[^>]*datetime="(\d{4}-\d\d-\d\d)', block)
        body = re.search(r'<div class="tgme_widget_message_text[^"]*"[^>]*>(.*?)</div>', block, re.S)
        if not post or not when or not body:
            continue
        text = plain(re.sub(r"<br\s*/?>", "\n", body.group(1)))
        if len(text) < 25 or not TG_JOB.search(text) or TG_NOT.search(text) or TG_MONEY.search(text):
            continue
        last = ""
        m = re.search(r"(?:last date|closing date|on or before|கடைசி (?:நாள்|தேதி))[^0-9]{0,25}(\d{1,2}[/.-]\d{1,2}[/.-]\d{4})", text, re.I)
        if m:
            last = iso(m.group(1))
        elif re.search(r"job ?(?:fair|mela|camp)|walk-?in|interview|முகாம்|நேர்காணல்", text, re.I):  # an event: gone after its day
            m = DATE.search(text)
            last = iso(m.group(0)) if m else ""
        date = when.group(1)
        if last and last < NOW.date().isoformat() or not last and date < oldest:
            continue
        head = re.split(r"\n|(?<=[.!?])\s", text.strip(), 1)[0].strip(" *•-–📢🔥✅📌")[:150] or text[:150]
        india, places = places_in(text, True)
        gov = bool(re.search(r"govt|government|tnpsc|upsc|ssc|rrb|ibps|rbi|bank|police|railway|அரசு|department|corporation|board|commission|district (?:collector|administration|health)|health society|nhm|municipal|collectorate|panchayat|ஊராட்சி|bhel|ongc|ntpc|aiesl|isro|drdo|air force|army|navy|psu|limited", text, re.I))
        national = re.search(r"\b(?:upsc|ssc|rrb|ibps|rbi|sbi|nabard|railways?|indian (?:army|navy|air force|bank|oil)|central government|all india|isro|drdo|lic|bsf|crpf|cisf|itbp|aiims|bank of \w+|\w+ bank|bhel|ongc|ntpc|aiesl|bel|hal|coal india|afcat|psu)\b", text, re.I)
        if national:
            places = []  # a national recruitment: open to all of India, wherever the body is
        elif not places and state and not gov:
            places = [[state, district]]  # a local private job posted on the district's channel
        location = ", ".join(x for x in reversed(places[0]) if x) if places else "All India"
        job = notice("telegram/" + name, head, title, location, places, "https://t.me/" + post.group(1), date, last)
        if not gov:
            job.update(kind="Company", category=category(head))
        yield job


TECHNOPARK = "https://technopark.in/job-details/{}"
TP_START = 34961  # a known job number, Dec 2026; later runs start from the highest number seen


def technopark_job(n):
    """One job of Technopark (Thiruvananthapuram), from the data its page carries; None if it is gone."""
    try:
        page = quick_get(TECHNOPARK.format(n)).decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise
    m = re.search(r'data-page="([^"]+)"', page)
    j = json.loads(html.unescape(m.group(1)))["props"].get("jobListing") if m else None
    if not j or j.get("status") != "APPROVED" or j.get("deleted_at"):
        return None
    return j


def technopark(state):
    """Jobs posted by companies in Technopark, the government IT park in Thiruvananthapuram (and its Kollam campus).
    Job numbers go up by one; a closed job's page is gone. Each run checks the jobs still open, then new numbers."""
    st = state.setdefault("technopark", {"max": TP_START, "open": [], "scanned": False})
    today = NOW.date().isoformat()
    todo = set(st["open"])
    if not st.get("scanned"):  # first run: look back about two months
        todo |= set(range(st["max"] - 1500, st["max"] + 1))
    found = {}
    with ThreadPoolExecutor(6) as pool:
        for n, j in zip(sorted(todo), pool.map(lambda n: technopark_job(n), sorted(todo))):
            if j:
                found[n] = j
        n, misses = st["max"] + 1, 0
        while misses < 40 and n < st["max"] + 3000:  # new numbers, in blocks of 20
            block = list(range(n, n + 20))
            for k, j in zip(block, pool.map(lambda k: technopark_job(k), block)):
                if j:
                    found[k], misses = j, 0
                else:
                    misses += 1
            n += 20
    st["scanned"] = True
    st["max"] = max([st["max"], *found])
    st["open"] = sorted(k for k, j in found.items() if (j.get("closing_date") or "9") >= today)
    for k in st["open"]:
        j = found[k]
        c = j.get("company") or {}
        where = "Kollam" if re.search(r"kollam", c.get("address") or "", re.I) else "Thiruvananthapuram"
        text = " ".join(plain(j.get(x) or "") for x in ("job_description", "preferred_skills"))
        job = make("technopark", k, j["job_title"], c.get("company") or "Technopark company", f"Technopark, {where}, Kerala", TECHNOPARK.format(k),
                   j.get("posted_date") or "", text, mode="On site", known_india=True)
        job["places"] = [["Kerala", where]]
        job["last"] = j.get("closing_date") or ""
        if j.get("is_walk_in"):
            job["note"] = "Walk-in " + (j.get("walk_in_start_date") or "") + (", " + j["walk_in_start_time"][:5] if j.get("walk_in_start_time") else "") + ". " + plain(j.get("walk_in_address_content") or "")[:200]
            job["title"] = "Walk-in: " + job["title"]
        how = []
        if j.get("contact_email"):
            how.append("email " + j["contact_email"])
        if c.get("website"):
            how.append("company site " + c["website"])
        if how:
            job["note"] = (job.get("note", "") + " Apply by " + " or ".join(how) + ".").strip()
        yield job


def notice_page(p):
    """A government page with a table of vacancies, described in companies.json."""
    if not allowed(p["url"]):
        raise ValueError("the site does not allow tools on this page")
    need = max(p["title_col"], p["last_col"], p.get("org_col", 0), p.get("date_col", 0))
    for cells, links in table_rows(get(p["url"]).decode("utf-8", "replace")):
        if len(cells) <= need:
            continue
        title, org = cells[p["title_col"]], cells[p["org_col"]] if "org_col" in p else p["name"]
        last = iso(cells[p["last_col"]])
        date = iso(cells[p["date_col"]], p.get("month_first", False)) if "date_col" in p else ""
        if not title or not last or word(NOT_A_VACANCY, title) or not is_open(date, last):
            continue
        files = [u for u in (urllib.parse.urljoin(p["url"], l) for l in links) if u.startswith("https://")]
        location = p.get("state") or "All India"
        places = [[p["state"], ""]] if p.get("state") else places_in(org + " " + title, True)[1]
        if places and not p.get("state"):
            location = ", ".join(x for x in reversed(places[0]) if x)
        yield notice("notices/" + p["name"], title[:220], org, location, places, (files or [p["url"]])[0], date, last)


def listed_notices(items, districts):
    """Big drives written by hand in companies.json. They disappear after the last date."""
    for n in items:
        if not is_open(n.get("date", ""), n["last"]):
            continue
        skip = n.get("not_in", [])
        places = [[n["state"], d] for d, _ in districts.get(n["state"], []) if d not in skip] or [[n["state"], ""]]
        yield notice("notices/listed", n["title"], n["org"], n["location"], places, n["url"], n.get("date", ""), n["last"], pay=n.get("pay", ""), need=n.get("need", ""), tags=n.get("tags", ""), note=n.get("note", ""))


def safe_url(u):
    return isinstance(u, str) and u.startswith("https://")


def load(name, empty):
    try:
        with open(os.path.join(HERE, name), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return empty


def save(name, text):
    path = os.path.join(HERE, name)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(path + ".tmp", path)


def main():
    began, today = time.time(), NOW.date().isoformat()
    with open(os.path.join(HERE, "companies.json"), encoding="utf-8") as f:
        cfg = json.load(f)
    old = load("jobs.json", {"jobs": [], "sources": []})
    state = load("boards.json", {"found_on": "", "boards": {}})
    boards = state["boards"]  # name -> [day last checked, jobs in India; -1 means the board is gone]
    if cfg.get("find_companies", True) and state["found_on"] < (NOW - timedelta(days=FIND_EVERY_DAYS)).date().isoformat():
        try:
            names, finished = find_boards(began + MINUTES * 60 * 0.4)
            new = names - boards.keys()
            boards.update({n: ["", 0] for n in new})
            print(f"Found {len(new)} new company boards")
            if finished:
                state["found_on"] = today
        except Exception as e:
            print(f"Could not look for new companies this time: {e}"[:200])

    mine = {f"{k}/{n}" for k in FEEDS for n in cfg.get(k, [])}
    last_ok = {s["name"]: s.get("last_ok", "") for s in old["sources"]}
    old_jobs = {}
    for j in old["jobs"]:
        old_jobs.setdefault(j["source"], []).append(j)
    india_only = cfg.get("india_only", True)
    NAMES.update(cfg.get("zoho", {}))

    def read(name, fn, arg):
        """Returns (source record, jobs). One broken source never stops the others."""
        try:
            got = []
            for j in fn(arg):
                if not safe_url(j["url"]):
                    continue
                if not j["india"] and j["kind"] == "Company":
                    near = [c for c, words in ABROAD.items() if word(words, j["location"])]
                    if near:
                        j.update(kind="Foreign", places=[[c, ""] for c in near], india=True)
                if j["india"] or not india_only:
                    got.append(j)
            time.sleep(0.5)
            return {"name": name, "ok": True, "count": len(got), "last_ok": NOW.isoformat()}, got
        except Exception as e:
            gone, ok = getattr(e, "code", 0) == 404, last_ok.get(name, "")
            fresh = ok and not gone and datetime.fromisoformat(ok) > NOW - timedelta(days=KEEP_IF_SOURCE_FAILS_DAYS)
            got = old_jobs.get(name, []) if fresh else []
            msg = "not found: check the company name" if gone else str(e)[:140] if isinstance(e, ValueError) else f"{type(e).__name__}: {e}"[:140]
            return {"name": name, "ok": False, "gone": gone, "count": len(got), "last_ok": ok, "error": msg}, got

    def board(name):
        kind, company = name.split("/", 1)
        return read(name, FEEDS[kind], company)

    always = sorted(mine | {n for n, v in boards.items() if v[1] > 0})
    retry = (NOW - timedelta(days=60)).date().isoformat()
    turns = sorted((n for n, v in boards.items() if n not in mine and (v[1] == 0 and v[0] < today or v[1] < 0 and v[0] < retry)), key=lambda n: (boards[n][0], hash(n)))
    districts = {}
    for st, names in load("districts.json", {}).items():
        for n in names.split(","):
            name, _, slug = n.strip().partition("=")
            districts.setdefault(st, []).append((name, slug if "=" in n else re.sub(r"[^a-z0-9]", "", name.lower())))
    sites = state.setdefault("districts", {})  # slug -> [page that worked or "", day last tried]
    wait_until = (NOW - timedelta(days=3)).date().isoformat()
    courts = state.setdefault("courts", {})  # the same, for district courts
    court_wait = (NOW - timedelta(days=10)).date().isoformat()
    visits, used = [], set()
    for st, l in districts.items():
        for d, slug in l:
            key = slug if slug not in used else slug + "-" + re.sub(r"[^a-z]", "", st.lower())  # Pratapgarh is in two states
            used.add(slug)
            page, tried_on = sites.get(key, ["", ""])
            if slug and (page or tried_on < wait_until):
                visits.append((st, d, slug, page, key))
            page, tried_on = courts.get(key, ["", ""])
            if slug and (page or tried_on < court_wait):
                visits.append((st, d, slug, page, "court:" + key))
    visits.sort(key=lambda v: (not v[3], v[0] != "Tamil Nadu", v[4].startswith("court:")))

    def visit(job):
        page, key = [""], job[4]
        court = key.startswith("court:")
        job = (*job[:4], key[6:] if court else key)

        def fetch(j):
            page[0], found = (court_site if court else district_site)(j)
            return found
        s, got = read(("court/" if court else "district/") + job[4], fetch, job)
        (courts if court else sites)[job[4]] = [page[0] or job[3], today]
        return s, got

    results, district_start = [], time.time()
    with ThreadPoolExecutor(12) as pool:
        for i in range(0, len(visits), 36):
            if time.time() > district_start + DISTRICT_MINUTES * 60:
                print("Stopped early on district sites; the rest are read next time.")
                break
            results += pool.map(visit, visits[i:i + 36])
    tried = [s for s, _ in results]
    for label, part in (("District sites", "district/"), ("District courts", "court/")):
        some = [s for s in tried if s["name"].startswith(part)]
        print(f"{label}: {sum(s['ok'] for s in some)} of {len(some)} read, {sum(s['count'] for s in some)} open notices")
    reasons = {}
    for s in tried:
        if not s["ok"]:
            reasons.setdefault(re.sub(r"'[^']*'", "", s["error"])[:80], []).append(s["name"].split("/")[1])
    for why, names in sorted(reasons.items(), key=lambda x: -len(x[1]))[:12]:
        print(f"  {len(names)} failed: {why} (such as {', '.join(names[:6])})")
    with ThreadPoolExecutor(6) as pool:
        results += pool.map(board, always)
        results += pool.map(lambda f: read("rss/" + f["name"], rss, f), cfg.get("rss", []))
        results += pool.map(lambda p: read("notices/" + p["name"], notice_page, p), cfg.get("notice_pages", []))
        known_tg = state.setdefault("telegram", {})  # channels found on government websites: name -> [state, district]
        for name, where in FOUND_TG.items():
            known_tg.setdefault(name, where)
        channels = {c["name"]: c for c in cfg.get("telegram", [])}
        for name, (st, d) in known_tg.items():
            channels.setdefault(name, {"name": name, "state": st, "district": d})
        results += pool.map(lambda ch: read("telegram/" + ch["name"], telegram, ch), list(channels.values())[:300])
        results.append(read("technopark", technopark, state))
        results.append(read("notices/listed", lambda items: listed_notices(items, districts), cfg.get("notices", [])))
        results += pool.map(lambda u: read("page/" + u, career_page, u), sorted({*cfg.get("career_pages", []), *state.get("pages", [])}))
        for i in range(0, len(turns), 60):
            if time.time() > began + MINUTES * 60:
                break
            results += pool.map(board, turns[i:i + 60])

    jobs, sources = [], []
    for s, got in results:
        name, board_of_mine = s["name"], s["name"] in mine
        gone = s.pop("gone", False)
        if name.split("/")[0] in FEEDS:
            if s["ok"]:
                boards[name] = [today, s["count"]]
            elif gone:
                boards[name] = [today, -1]
            else:
                boards[name] = [today, boards.get(name, ["", 0])[1]]
        if s["count"] or board_of_mine or name.startswith(("rss/", "page/", "notices/")):
            sources.append(s)
            print(f"{'ok  ' if s['ok'] else 'FAIL'} {name}: {s['count']} jobs {s.get('error', '')}")
        jobs += got
    state["boards"] = dict(sorted(boards.items()))
    save("boards.json", json.dumps(state, separators=(",", ":")).replace('],"', '],\n"'))
    if not any(s["ok"] for s, _ in results):
        sys.exit("Every source failed, so jobs.json was left unchanged.")
    seen, unique = set(), []
    for j in sorted(jobs, key=lambda j: j["date"], reverse=True):  # newest copy wins
        key = (j["company"].lower(), j["title"].lower(), j["location"].lower()) if j["kind"] != "Government" else j["id"]
        if key not in seen:
            seen.add(key)
            unique.append({k: v for k, v in j.items() if k != "india"})
    known = [v for v in boards.values() if v[1] >= 0]
    save("jobs.json", json.dumps({
        "updated": NOW.isoformat(), "boards_known": len(known), "boards_checked": sum(bool(v[0]) for v in known),
        "districts_known": sum(bool(v[0]) for v in sites.values()), "courts_known": sum(bool(v[0]) for v in courts.values()), "districts": DISTRICTS, "cities": CITIES, "abroad": sorted({p[0] for j in unique if j["kind"] == "Foreign" for p in j["places"]}), "states": STATES, "needs_india": sorted(NEEDS_INDIA), "categories": CATEGORIES,  # used by the Refresh button
        "sources": sorted(sources, key=lambda s: -s["count"]), "jobs": unique}, ensure_ascii=False).replace('}, {"id"', '},\n{"id"'))
    print(f"Saved {len(unique)} jobs. {len(known)} company boards known, {sum(bool(v[0]) for v in known)} checked so far.")


if __name__ == "__main__":
    main()
