"""Finds local employers in every district and their careers pages.

1. OpenStreetMap (free, open data) gives the hospitals, schools, shops, factories
   and offices in a district that have a website. One state is read per run.
2. Each website is visited, if its rules allow it, to look for a careers page.
3. The result goes to employers/<state>.json, which the website shows under each
   district. Career pages with standard job data are passed on to collector.py.

Map data (c) OpenStreetMap contributors, Open Database Licence.
"""
import difflib, html, json, os, re, time, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import collector as c

MINUTES = float(os.environ.get("EK_EMPLOYER_MINUTES", 14))
CODES = {"Tamil Nadu": "TN", "Kerala": "KL", "Puducherry": "PY", "Karnataka": "KA", "Andhra Pradesh": "AP", "Telangana": "TG", "Maharashtra": "MH", "Delhi": "DL", "Gujarat": "GJ", "Haryana": "HR", "Punjab": "PB",
         "Uttar Pradesh": "UP", "West Bengal": "WB", "Rajasthan": "RJ", "Madhya Pradesh": "MP", "Odisha": "OD", "Goa": "GA", "Bihar": "BR", "Jharkhand": "JH", "Chhattisgarh": "CG", "Uttarakhand": "UK", "Himachal Pradesh": "HP",
         "Assam": "AS", "Jammu and Kashmir": "JK", "Chandigarh": "CH", "Tripura": "TR", "Meghalaya": "ML", "Manipur": "MN", "Nagaland": "NL", "Mizoram": "MZ", "Sikkim": "SK", "Arunachal Pradesh": "AR", "Andaman and Nicobar": "AN", "Ladakh": "LA"}
SKIP_SITE = re.compile(r"facebook|instagram|wikipedia|wikidata|google\.|youtu|twitter|x\.com|linkedin|justdial|tripadvisor|indiamart|gov\.in$|nic\.in$|booking\.com|business\.site|whatsapp|wa\.me|bit\.ly|blogspot|agoda|oyorooms|makemytrip", re.I)
SKIP_KIND = {"amenity=bank", "amenity=atm", "amenity=fuel", "amenity=charging_station", "amenity=place_of_worship", "amenity=post_office", "amenity=police", "office=government", "amenity=townhall", "amenity=post_box"}
KINDS = [("Hospital or clinic", r"hospital|clinic|doctors|dentist|healthcare|blood_bank|laboratory|pharmacy|optician"), ("School", r"=school|kindergarten"), ("College", r"college|university|educational|training|research"), ("Hotel or restaurant", r"hotel|restaurant|cafe|fast_food|guest_house|resort|hostel|food_court|bakery"),
         ("Factory or industry", r"works|industrial|factory|craft="), ("IT or office", r"office="), ("Shop", r"shop=|marketplace|supermarket"), ("Cinema or leisure", r"cinema|leisure|theatre|attraction")]
ROLES = ["nurse", "doctor", "pharmacist", "lab technician", "radiographer", "physiotherapist", "dietician", "ward assistant", "receptionist", "teacher", "professor", "lecturer", "librarian", "principal", "warden", "accountant", "cashier", "billing", "sales executive",
         "sales", "marketing", "telecaller", "customer support", "driver", "security", "electrician", "plumber", "welder", "fitter", "machine operator", "cnc", "supervisor", "site engineer", "civil engineer", "mechanical engineer", "electrical engineer", "quality", "production",
         "maintenance", "store keeper", "warehouse", "delivery", "chef", "cook", "waiter", "steward", "housekeeping", "front office", "hr", "office assistant", "data entry", "tailor", "merchandiser", "designer", "software developer", "web developer", "developer", "programmer", "tester", "business development", "counsellor", "trainer", "coach", "technician", "helper", "intern", "fresher"]
GOOD = re.compile(r"career|vacanc|\bjobs?\b|recruitment|join[\s_-]?(?:us|our)|work[\s_-]?with[\s_-]?us|\bhiring\b|job[\s_-]?openings?|current[\s_-]?openings?", re.I)
BAD = re.compile(r"guid|placement|counsel|campus|drive|fair|cell|lecture|admission|reopen|workshop|seminar|courses?|alumni|news|event|blog|tender|result|\.(?:pdf|jpe?g|png|docx?)$", re.I)
OPEN = re.compile(r"current (?:job )?(?:openings?|vacanc)|we(?:'|’| a)re (?:currently )?(?:hiring|looking for)|open positions?|urgent(?:ly)? (?:required|hiring|requirement)|now hiring|job openings?|vacanc(?:y|ies)|\bwanted\b", re.I)
CLOSED = re.compile(r"no (?:current |open )?(?:vacanc|openings?|positions?|jobs?)|not (?:currently )?hiring|currently no", re.I)


def overpass(query):
    last = None
    for host in ("https://overpass-api.de/api/interpreter", "https://overpass.kumi.systems/api/interpreter"):
        for wait in (20, 0):
            try:
                req = urllib.request.Request(host, data=urllib.parse.urlencode({"data": query}).encode(), headers={"User-Agent": c.AGENT + " (github.com/rejinrenganathan/ekclick)"})
                with urllib.request.urlopen(req, timeout=150) as r:
                    return json.loads(r.read())["elements"]
            except Exception as e:
                last = e
                print(f"  {host.split('/')[2]}: {type(e).__name__} {e}"[:160])
                time.sleep(wait)
    raise last


ALIAS = {"sivagangai": "Sivaganga", "chennai": "Chennai", "tirupattur": "Tirupathur", "bangalore urban": "Bengaluru Urban", "bangalore rural": "Bengaluru Rural", "mysore": "Mysuru", "belgaum": "Belagavi", "gulbarga": "Kalaburagi", "aurangabad": "Chhatrapati Sambhajinagar",
         "ahmednagar": "Ahilyanagar", "osmanabad": "Dharashiv", "mumbai city": "Mumbai", "spsr nellore": "Nellore", "sri potti sriramulu nellore": "Nellore", "y.s.r.": "YSR Kadapa"}


def match_district(state, name):
    ours, n = c.DISTRICTS.get(state, []), re.sub(r"\s*(?:district|\(.*\))\s*", " ", name or "", flags=re.I).strip()
    if ALIAS.get(n.lower()) in ours:
        return ALIAS[n.lower()]
    low = {d.lower(): d for d in ours}
    got = difflib.get_close_matches(n.lower(), low, 1, 0.8)
    return low[got[0]] if got else ""


def read_map(state):
    """Places with a website, district by district."""
    found, unknown, failed = {}, [], []
    districts = overpass(f'[out:json][timeout:120];area["ISO3166-2"="IN-{CODES[state]}"]->.s;rel(area.s)["boundary"="administrative"]["admin_level"="5"];out tags;')
    rows = []
    for rel in districts:
        name = rel["tags"].get("name:en") or rel["tags"].get("name") or ""
        district = match_district(state, name)
        if not district:
            unknown.append(name)
            continue
        time.sleep(1.5)  # a free public service: one small request at a time
        try:
            rows += [(district, e.get("tags", {})) for e in overpass(f'[out:json][timeout:120];area({3600000000 + rel["id"]})->.a;(nwr(area.a)["website"]["name"];nwr(area.a)["contact:website"]["name"];);out tags;')]
        except Exception as e:
            failed.append(f"{district} ({type(e).__name__})")
    if failed:
        print(f"  Not read in {state}: {', '.join(failed)}")
    if not rows:
        raise ValueError(f"no places found in {len(districts)} districts")
    for district, t in rows:
        kind = next((f"{k}={t[k]}" for k in ("amenity", "healthcare", "shop", "tourism", "office", "industrial", "man_made", "craft", "leisure", "building") if k in t), "")
        if kind in SKIP_KIND:
            continue
        url = (t.get("website") or t.get("contact:website")).strip().split(";")[0]
        url = url if re.match(r"https?://", url) else "https://" + url
        host = urllib.parse.urlsplit(url).netloc.lower()
        if not re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,}", host) or SKIP_SITE.search(host):
            continue
        name = re.sub(r"\s*blood (?:bank|centre|center)$", "", t.get("name:en") or t["name"], flags=re.I)
        site = found.setdefault(host, {"name": name[:90], "kind": next((k for k, rule in KINDS if re.search(rule, kind)), "Business"), "places": []})
        if district not in site["places"]:
            site["places"].append(district)
    if unknown:
        print(f"  Districts not matched in {state}: {', '.join(unknown)}")
    return found


def visit(host):
    """Returns {} if there is no careers page, or what was found."""
    home = error = None
    for base in (f"https://{host}/", f"http://{host}/"):
        try:
            if not c.allowed(base):
                return {}
            home = c.quick_get(base)[:3_000_000].decode("utf-8", "replace")
            break
        except Exception as e:
            error = e
    if home is None:
        raise error
    out, links = {"boards": sorted(c.boards_in(home))}, []
    root = ".".join(host.split(".")[-3:]).removeprefix("www.")
    for m in re.finditer(r"""<a\s[^>]*href=["']([^"']+)["'][^>]*>(.*?)</a>""", home, re.S | re.I):
        link, label = urllib.parse.urljoin(base, html.unescape(m.group(1)).strip()), c.plain(m.group(2))[:60]
        p = urllib.parse.urlsplit(link)
        path = p.path + " " + p.query
        if link.startswith("http") and (p.netloc.endswith(root) or GOOD.search(p.netloc)) and (GOOD.search(label) or GOOD.search(path)) and not BAD.search(label) and not BAD.search(path) and (p.path.strip("/") or GOOD.search(p.netloc)):
            score = (bool(re.search(r"career|vacanc|\bjobs?\b|opening", label, re.I)) + bool(re.search(r"career|vacanc|jobs?|opening", path, re.I)), -len(p.path))
            links.append((score, link.split("#")[0]))
    for _, link in sorted(set(links), reverse=True)[:2]:
        try:
            page = c.quick_get(link)[:3_000_000].decode("utf-8", "replace")
        except Exception:
            continue
        out["boards"] = sorted(set(out["boards"]) | c.boards_in(page))
        text = c.plain(re.sub(r"<(script|style|nav|header|footer|noscript)\b.*?</\1>", " ", page, flags=re.S | re.I))
        if len(text) < 60 or re.search(r"page not found|404 error|error 404|coming soon|under construction", text[:600], re.I):
            continue
        roles = [r for r in ROLES if re.search(r"(?<![a-z])" + r.replace(" ", r"[\s-]*") + r"s?(?![a-z])", text, re.I)]
        roles = [r for r in roles if not any(r != o and r in o for o in roles)]
        out.update(page=link, open=bool(OPEN.search(text)) and not CLOSED.search(text), roles=roles[:8] if len(roles) < 16 else [], data="JobPosting" in page)
        break
    return out if out.get("page") or out["boards"] else {}


def main():
    began, today = time.time(), c.NOW.date()
    days = lambda n: (today - timedelta(days=n)).isoformat()
    state = c.load("employers_state.json", {"maps": {}, "sites": {}})
    maps, sites = state["maps"], state["sites"]  # sites: host -> {s, name, kind, places, day, ...}
    due = [s for s in CODES if maps.get(s, "") < days(30)]
    for s in due[:1]:
        try:
            found = read_map(s)
            for host, v in found.items():
                old = sites.get(host, {})
                if old.get("s", s) == s:
                    sites[host] = {**old, "s": s, **v}
            maps[s] = today.isoformat()
            print(f"Map: {len(found)} employers with a website in {s}")
        except Exception as e:
            print(f"Map of {s} could not be read this time: {type(e).__name__} {e}"[:200])
    order = list(CODES)
    wait = lambda v: 7 if v.get("page") else 45
    todo = sorted((h for h, v in sites.items() if v.get("day", "") <= days(wait(v)) or not v.get("day")), key=lambda h: (bool(sites[h].get("day")), order.index(sites[h]["s"]), sites[h].get("day", "")))

    def one(host):
        if time.time() > began + MINUTES * 60:
            return 0
        v = sites[host]
        try:
            got = visit(host)
            for k in ("page", "open", "roles", "data", "boards", "fails"):
                v.pop(k, None)
            v.update({k: x for k, x in got.items() if x})
        except Exception:
            v["fails"] = v.get("fails", 0) + 1
            if v["fails"] > 2:  # the website is gone
                v.pop("page", None)
        v["day"] = today.isoformat()
        return 1

    with ThreadPoolExecutor(20) as pool:
        done = sum(pool.map(one, todo))
    os.makedirs(os.path.join(c.HERE, "employers"), exist_ok=True)
    total = 0
    for s in {v["s"] for v in sites.values()}:
        rows = [{"n": v["name"], "k": v["kind"], "d": v["places"], "u": v["page"], **({"o": 1} if v.get("open") else {}), **({"r": v["roles"]} if v.get("roles") else {})}
                for v in sites.values() if v["s"] == s and v.get("page") and len(v["places"]) <= 8]
        rows.sort(key=lambda r: (-r.get("o", 0), -len(r.get("r", [])), r["n"]))
        total += len(rows)
        c.save(os.path.join("employers", re.sub(r"[^a-z0-9]+", "-", s.lower()) + ".json"), json.dumps(rows, ensure_ascii=False).replace('}, {"n"', '},\n{"n"'))
    shared = c.load("boards.json", {"found_on": "", "boards": {}})  # hand useful pages to collector.py
    for v in sites.values():
        for b in v.get("boards", []):
            shared["boards"].setdefault(b, ["", 0])
    shared["pages"] = sorted(v["page"] for v in sites.values() if v.get("data") and v["page"].startswith("https://"))[:150]
    c.save("boards.json", json.dumps(shared, separators=(",", ":")).replace('],"', '],\n"'))
    c.save("employers_state.json", json.dumps(state, ensure_ascii=False, separators=(",", ":")).replace('},"', '},\n"'))
    print(f"Visited {done} of {len(todo)} waiting websites. {total} local employers with a careers page, {sum(bool(v.get('open')) for v in sites.values())} mention openings, {len(shared['pages'])} with standard job data.")


if __name__ == "__main__":
    main()
