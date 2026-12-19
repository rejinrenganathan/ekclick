"""Finds local employers in every district and their careers pages.

1. OpenStreetMap (free, open data) gives the hospitals, schools, shops, factories
   and offices in a district that have a website. The map of one part of India is downloaded in bulk per run.
2. Each website is visited, if its rules allow it, to look for a careers page.
3. The result goes to employers/<state>.json, which the website shows under each
   district. Career pages with standard job data are passed on to collector.py.

Map data (c) OpenStreetMap contributors, Open Database Licence.
"""
import difflib, html, json, os, re, shutil, subprocess, tempfile, time, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import collector as c

FIRST = {"Kanyakumari"}  # districts whose websites are visited before all others
MINUTES = float(os.environ.get("EK_EMPLOYER_MINUTES", 14))
CODES = {"Tamil Nadu": "TN", "Kerala": "KL", "Puducherry": "PY", "Karnataka": "KA", "Andhra Pradesh": "AP", "Telangana": "TG", "Maharashtra": "MH", "Delhi": "DL", "Gujarat": "GJ", "Haryana": "HR", "Punjab": "PB",
         "Uttar Pradesh": "UP", "West Bengal": "WB", "Rajasthan": "RJ", "Madhya Pradesh": "MP", "Odisha": "OD", "Goa": "GA", "Bihar": "BR", "Jharkhand": "JH", "Chhattisgarh": "CG", "Uttarakhand": "UK", "Himachal Pradesh": "HP",
         "Assam": "AS", "Jammu and Kashmir": "JK", "Chandigarh": "CH", "Tripura": "TR", "Meghalaya": "ML", "Manipur": "MN", "Nagaland": "NL", "Mizoram": "MZ", "Sikkim": "SK", "Arunachal Pradesh": "AR", "Andaman and Nicobar": "AN", "Ladakh": "LA"}
SKIP_SITE = re.compile(r"facebook|instagram|wikipedia|wikidata|google\.|youtu|twitter|x\.com|linkedin|justdial|tripadvisor|indiamart|gov\.in$|nic\.in$|booking\.com|business\.site|whatsapp|wa\.me|bit\.ly|blogspot|agoda|oyorooms|makemytrip", re.I)
SKIP_KIND = {"amenity=bank", "amenity=atm", "amenity=fuel", "amenity=charging_station", "amenity=place_of_worship", "amenity=post_office", "amenity=police", "office=government", "amenity=townhall", "amenity=post_box"}
KINDS = [("Hospital or clinic", r"hospital|clinic|doctors|dentist|healthcare|blood_bank|laboratory|pharmacy|optician"), ("School", r"=school|kindergarten"), ("College", r"college|university|educational|training|research"), ("Hotel or restaurant", r"hotel|restaurant|cafe|fast_food|guest_house|resort|hostel|food_court|bakery"),
         ("Factory or industry", r"works|industrial|factory|craft="), ("IT or office", r"office="), ("Shop", r"shop=|marketplace|supermarket"), ("Cinema or leisure", r"cinema|leisure|theatre|attraction")]
ROLES = ["nurse", "doctor", "pharmacist", "lab technician", "radiographer", "physiotherapist", "dietician", "ward assistant",
         "receptionist", "teacher", "professor", "lecturer", "librarian", "warden", "accountant", "cashier", "billing executive", "sales executive", "sales manager", "marketing executive", "marketing manager", "telecaller", "customer support", "driver", "security guard", "electrician", "plumber", "welder", "fitter", "machine operator", "cnc operator", "supervisor",
         "site engineer", "civil engineer", "mechanical engineer", "electrical engineer", "quality inspector", "quality engineer", "production engineer", "production manager", "maintenance engineer", "store keeper", "warehouse", "delivery executive", "delivery partner", "chef", "cook", "waiter", "steward", "housekeeping",
         "front office", "hr executive", "hr manager", "office assistant", "data entry", "tailor", "merchandiser", "graphic designer", "designer", "software developer", "web developer", "developer", "programmer", "tester", "business development", "counsellor", "trainer", "coach", "technician", "helper", "intern", "fresher"]
GOOD = re.compile(r"career|vacanc|\bjobs?\b|recruitment|join[\s_-]?(?:us|our)|work[\s_-]?with[\s_-]?us|\bhiring\b|job[\s_-]?openings?|current[\s_-]?openings?", re.I)
BAD = re.compile(r"guid|placement|counsel|campus|drive|fair|cell|lecture|admission|reopen|workshop|seminar|courses?|alumni|news|event|blog|tender|result|\.(?:pdf|jpe?g|png|webp|docx?)\b", re.I)
OPEN = re.compile(r"current (?:job )?(?:openings?|vacanc)|we(?:'|’| a)re (?:currently )?(?:hiring|looking for)|open positions?|urgent(?:ly)? (?:required|hiring|requirement)|now hiring|job openings?|vacanc(?:y|ies)|\bwanted\b", re.I)
CLOSED = re.compile(r"no (?:current |open )?(?:vacanc|openings?|positions?|jobs?)|not (?:currently )?hiring|currently no", re.I)


ZONES = ["southern", "western", "northern", "central", "eastern", "north-eastern"]  # bulk map files from Geofabrik


def osm(*args):
    subprocess.run(("osmium",) + args, check=True, capture_output=True, timeout=900)


def shapes(path):
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip("\x1e\n ")
            if line:
                yield json.loads(line)


def rings(geometry):
    g = geometry["coordinates"]
    return [p[0] for p in (g if geometry["type"] == "MultiPolygon" else [g])]


def box(points):
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return min(xs), min(ys), max(xs), max(ys)


def inside(x, y, area):
    for ring, (x1, y1, x2, y2) in area:
        if not (x1 <= x <= x2 and y1 <= y <= y2):
            continue
        hit, j = False, len(ring) - 1
        for i in range(len(ring)):
            (xi, yi), (xj, yj) = ring[i][:2], ring[j][:2]
            if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi:
                hit = not hit
            j = i
        if hit:
            return True
    return False


def middle(geometry):
    g = geometry["coordinates"]
    while isinstance(g[0][0] if isinstance(g[0], list) else 0, list):
        g = g[0]
    if not isinstance(g[0], list):
        return g[0], g[1]
    x1, y1, x2, y2 = box(g)
    return (x1 + x2) / 2, (y1 + y2) / 2


ALIAS = {"sivagangai": "Sivaganga", "chennai": "Chennai", "tirupattur": "Tirupathur", "bangalore urban": "Bengaluru Urban", "bangalore rural": "Bengaluru Rural", "mysore": "Mysuru", "belgaum": "Belagavi", "gulbarga": "Kalaburagi", "aurangabad": "Chhatrapati Sambhajinagar",
         "ahmednagar": "Ahilyanagar", "osmanabad": "Dharashiv", "mumbai city": "Mumbai", "spsr nellore": "Nellore", "sri potti sriramulu nellore": "Nellore", "y.s.r.": "YSR Kadapa"}


def match_district(state, name):
    ours, n = c.DISTRICTS.get(state, []), re.sub(r"\s*(?:district|\(.*\))\s*", " ", name or "", flags=re.I).strip()
    if ALIAS.get(n.lower()) in ours:
        return ALIAS[n.lower()]
    low = {d.lower(): d for d in ours}
    got = difflib.get_close_matches(n.lower(), low, 1, 0.8)
    return low[got[0]] if got else ""


def read_map(zone):
    """Places with a website in one part of India: host -> name, kind, state and districts."""
    found, unknown = {}, []
    with tempfile.TemporaryDirectory() as tmp:
        raw, some, pois, areas = (os.path.join(tmp, n) for n in ("raw.osm.pbf", "some.osm.pbf", "pois.geojsonseq", "areas.geojsonseq"))
        req = urllib.request.Request(f"https://download.geofabrik.de/asia/india/{zone}-zone-latest.osm.pbf", headers={"User-Agent": c.AGENT})
        with urllib.request.urlopen(req, timeout=120) as r, open(raw, "wb") as f:
            shutil.copyfileobj(r, f, 1 << 20)
        osm("tags-filter", raw, "nwr/website", "nwr/contact:website", "-o", some)
        osm("export", some, "-f", "geojsonseq", "-o", pois)
        osm("tags-filter", raw, "r/admin_level=4,5", "-o", some, "--overwrite")
        osm("export", some, "-f", "geojsonseq", "--geometry-types=polygon", "-o", areas)
        states, districts = [], []
        for a in shapes(areas):
            t = a["properties"]
            if t.get("boundary") != "administrative" or t.get("admin_level") not in ("4", "5"):
                continue
            area = [(ring, box(ring)) for ring in rings(a["geometry"])]
            name = t.get("name:en") or t.get("name") or ""
            if t["admin_level"] == "5":
                districts.append((name, area))
            else:
                state = next((s for s, k in CODES.items() if t.get("ISO3166-2") == "IN-" + k or s.lower() == name.lower()), "")
                if state:
                    states.append((state, area))
        places = []
        for name, area in districts:
            ring, (x1, y1, x2, y2) = max(area, key=lambda a: len(a[0]))
            tests = [((x1 + x2) / 2, (y1 + y2) / 2)] + [tuple(p[:2]) for p in ring[::max(1, len(ring) // 8)]]
            votes = [s for x, y in tests for s, sa in states if inside(x, y, sa)]
            state = max(set(votes), key=votes.count) if votes else ""
            ours = match_district(state, name) if state else ""
            if ours:
                places.append((state, ours, area))
            else:
                unknown.append(f"{name} ({state or 'no state'})")
        print(f"  {zone}: {len(states)} states, {len(places)} districts matched; not matched: {', '.join(unknown)[:900]}")
        rows = []
        for p in shapes(pois):
            t = p["properties"]
            if not t.get("name") or not (t.get("website") or t.get("contact:website")):
                continue
            x, y = middle(p["geometry"])
            hit = next(((s, d) for s, d, area in places if inside(x, y, area)), None)
            if hit:
                rows.append((*hit, t))
    for state, district, t in rows:
        kind = next((f"{k}={t[k]}" for k in ("amenity", "healthcare", "shop", "tourism", "office", "industrial", "man_made", "craft", "leisure", "building") if k in t), "")
        if kind in SKIP_KIND:
            continue
        url = (t.get("website") or t.get("contact:website")).strip().split(";")[0]
        url = url if re.match(r"https?://", url) else "https://" + url
        host = urllib.parse.urlsplit(url).netloc.lower()
        if not re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,}", host) or SKIP_SITE.search(host):
            continue
        name = re.sub(r"\s*blood (?:bank|centre|center)$", "", t.get("name:en") or t["name"], flags=re.I)
        site = found.setdefault(host, {"name": name[:90], "kind": next((k for k, rule in KINDS if re.search(rule, kind)), "Business"), "places": [], "s": state})
        if district not in site["places"]:
            site["places"].append(district)
    return found


GENERIC = re.compile(r"home|welcome|index|untitled|career|jobs?\b|opportunit|apply|portal|facebook|work (?:at|with)|join|build|future|start|talent|hiring|openings?|search|vacanc|position|login|sign in", re.I)
ATS_HOST = re.compile(r"myworkdayjobs|icims|freshteam|jobs2web|theresumator|softgarden|trakstar|zohorecruit|darwinbox|smartrecruiters|workable|recruitee|successfactors|taleo|oraclecloud|ultipro|jobvite|bamboohr|teamtailor|personio|ttcportals|greenhouse|lever|ashbyhq|breezy|keka", re.I)


def firm_name(host):
    """accenture.wd103.myworkdayjobs.com -> Accenture, careers.dhl.com -> DHL."""
    parts = [p for p in host.lower().removeprefix("www.").split(".") if p]
    if ATS_HOST.search(host):
        name = re.sub(r"^(?:india)?(?:careers?|jobs?)-|-(?:careers?|jobs?)$", "", parts[0])
    else:
        rest = parts[:-2] if len(parts) > 2 and parts[-2] in ("co", "com", "org", "net", "ac") and len(parts[-1]) == 2 else parts[:-1]
        rest = [p for p in rest if not re.fullmatch(r"careers?|jobs?|apply|hire|recruit\w*|en|in|india|global|www\d?|career-india|india-?careers", p)] or rest
        name = rest[-1] if rest else parts[0]
    name = name.replace("-", " ")
    return name.upper() if len(name) <= 4 else name.title()


def visit(host, extra=()):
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
    out, links = {"boards": sorted(c.boards_in(home)), "tg": sorted(c.telegram_links(home))[:3]}, []
    title = re.search(r"<title[^>]*>(.*?)</title>", home, re.S | re.I)
    if title:
        out["title"] = re.split(r"\s+[|\-–—:]\s+", c.plain(title.group(1)))[0].strip()[:90]
    root = ".".join(host.split(".")[-3:]).removeprefix("www.")
    for m in re.finditer(r"""<a\s[^>]*href=["']([^"']+)["'][^>]*>(.*?)</a>""", home, re.S | re.I):
        link, label = urllib.parse.urljoin(base, html.unescape(m.group(1)).strip()), c.plain(m.group(2))[:60]
        p = urllib.parse.urlsplit(link)
        path = f"{p.path} {p.query}".strip()
        if link.startswith("http") and (p.netloc.endswith(root) or GOOD.search(p.netloc)) and (GOOD.search(label) or GOOD.search(path)) and not BAD.search(label) and not BAD.search(path) and (p.path.strip("/") or GOOD.search(p.netloc)):
            score = (bool(re.search(r"career|vacanc|\bjobs?\b|opening", label, re.I)) + bool(re.search(r"career|vacanc|jobs?|opening", path, re.I)), -len(p.path))
            links.append((score, link.split("#")[0]))
    tries = [link for _, link in sorted(set(links), reverse=True)[:2]]
    for u in extra:  # job pages known from Web Data Commons: their listing page, then the page itself
        parent = u.rstrip("/").rsplit("/", 1)[0] + "/" if u.rstrip("/").count("/") > 3 else ""
        tries += [x for x in (parent, u) if x and x not in tries and c.allowed(x)]
    for link in tries[:5]:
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
    return out if out.get("page") or out["boards"] or out["tg"] else {}


def main():
    began, today = time.time(), c.NOW.date()
    days = lambda n: (today - timedelta(days=n)).isoformat()
    state = c.load("employers_state.json", {"maps": {}, "sites": {}})
    maps, sites = state["maps"], state["sites"]  # sites: host -> {s, name, kind, places, day, ...}
    due = [z for z in ZONES if maps.get(z, "") < days(40)]
    if due and shutil.which("osmium"):
        z = due[0]
        try:
            found = read_map(z)
            for host, v in found.items():
                sites[host] = {**sites.get(host, {}), **v}
            maps[z] = today.isoformat()
            print(f"Map: {len(found)} employers with a website in the {z} part of India")
        except Exception as e:
            print(f"The {z} map could not be read this time: {type(e).__name__} {e}"[:300])
    data = c.load("wdc_hosts.json", {})
    wdc = data.get("hosts", {})  # employers' websites with job data, from Web Data Commons
    added = firms = 0
    for host, v in wdc.items():
        if v["s"] in CODES and not SKIP_SITE.search(host) and host not in sites and "www." + host not in sites:
            sites[host] = {"name": firm_name(host), "kind": "Company", "places": v["d"], "s": v["s"], "wdc": 1}
            added += 1
    for host, v in data.get("firms", {}).items():  # local businesses of every kind with a website, by district
        if v["s"] in CODES and not SKIP_SITE.search(host) and host not in sites and "www." + host not in sites:
            sites[host] = {"name": firm_name(host), "kind": v["k"], "places": v["d"], "s": v["s"], "wdc": 1}
            firms += 1
    if added or firms:
        print(f"Web Data Commons: {added} new employer websites with job data, {firms} new local businesses")
    order = list(CODES)
    wait = lambda v: 7 if v.get("page") else 45
    first = lambda v: not set(v.get("places", [])) & FIRST
    todo = sorted((h for h, v in sites.items() if v.get("day", "") <= days(wait(v)) or not v.get("day")), key=lambda h: (bool(sites[h].get("day")), first(sites[h]), order.index(sites[h]["s"]), sites[h].get("day", "")))

    def one(host):
        if time.time() > began + MINUTES * 60:
            return 0
        v = sites[host]
        try:
            got = visit(host, wdc.get(host.removeprefix("www."), {}).get("u", [])[:1] if v.get("wdc") else ())
            for k in ("page", "open", "roles", "data", "boards", "fails", "tg"):
                v.pop(k, None)
            title = got.pop("title", "")
            if v.get("wdc"):
                v["name"] = title if len(title) > 2 and not GENERIC.search(title) else firm_name(host)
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
        rows = [{"n": v["name"], "k": v["kind"], "d": [d for d in v["places"] if d in c.DISTRICTS.get(s, [])], "u": v["page"], **({"o": 1} if v.get("open") else {}), **({"r": v["roles"]} if v.get("roles") else {})}
                for v in sites.values() if v["s"] == s and v.get("page") and len(v["places"]) <= 8]
        rows.sort(key=lambda r: (-r.get("o", 0), -len(r.get("r", [])), r["n"]))
        total += len(rows)
        c.save(os.path.join("employers", re.sub(r"[^a-z0-9]+", "-", s.lower()) + ".json"), json.dumps(rows, ensure_ascii=False).replace('}, {"n"', '},\n{"n"'))
    shared = c.load("boards.json", {"found_on": "", "boards": {}})  # hand useful pages to collector.py
    for v in sites.values():
        for b in v.get("boards", []):
            shared["boards"].setdefault(b, ["", 0])
    tg = shared.setdefault("telegram", {})  # channels linked from employers' websites, read by collector.py
    for v in sites.values():
        for name in v.get("tg", []):
            tg.setdefault(name, [v["s"], (v.get("places") or [""])[0]])
    shared["pages"] = sorted(v["page"] for v in sites.values() if v.get("data") and v["page"].startswith("https://"))[:600]
    c.save("boards.json", json.dumps(shared, separators=(",", ":")).replace('],"', '],\n"'))
    c.save("employers_state.json", json.dumps(state, ensure_ascii=False, separators=(",", ":")).replace('},"', '},\n"'))
    print(f"Visited {done} of {len(todo)} waiting websites. {total} local employers with a careers page, {sum(bool(v.get('open')) for v in sites.values())} mention openings, {len(shared['pages'])} with standard job data.")


if __name__ == "__main__":
    main()
