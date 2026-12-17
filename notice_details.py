"""Reads the Tamil Nadu government notice files and adds key details to jobs.json.

Runs after collector.py. Most notices are scans, so it uses OCR (tesseract, Tamil
and English). It only reports what it can find clearly; everything else is left
out, because a wrong age limit or salary is worse than none. Each file is read
once and remembered in details.json.
"""
import json, os, re, shutil, subprocess, tempfile, time
from concurrent.futures import ThreadPoolExecutor

import collector as c

VERSION = 2        # raise this to read every notice again after changing the rules
MINUTES = 15
LANG = {"Tamil Nadu": "tam+eng"}
os.environ["OMP_THREAD_LIMIT"] = "1"


def tidy(t):
    t = t.replace("\u200c", "").replace("\u200d", "")
    t = re.sub("[\u0be6-\u0bf2]", "#", t)  # old Tamil numerals here are misread letters, never real numbers
    return re.sub(r"\s+", " ", t)


def without_form(t):
    """Leave out the blank application form, which lists qualifications nobody asked for."""
    m = re.search(r"application form (?:photo|for)|விண்ணப்பப்? ?படிவம் (?:1|பெயர்|புகைப்)|விண்ணப்பதாரரின் பெயர்|name of the (?:applicant|candidate)|father'?s name", t, re.I)
    return t[:m.start()] if m else t


def pay(t):
    """Monthly pay. Small sums (stamps, fees) and yearly sums are ignored."""
    found = []
    money = r"(?:ரூ|Rs|₹|INR)[\s.:-]*|(?<=[\s(|])"
    for m in re.finditer(r"(?:" + money + r")(\d{1,2},\d{2},\d{3}|\d{1,3},\d{3}|\d{4,6})\s*(?:/|\.00|-\s*(?:ரூ|Rs)?\.?\s*(\d{1,2},\d{2},\d{3}|\d{1,3},\d{3}|\d{4,6}))", t):
        marked = re.match(r"ரூ|Rs|₹|INR", m.group(0))
        after = t[m.end():m.end() + 2]
        if not marked and not (t[m.end() - 1] == "/" and after[:1] in "-—–"):
            continue
        around = t[max(0, m.start() - 60):m.end() + 60]
        if re.search(r"fee|கட்டண|அஞ்சல்|postal|stamp|per (?:day|visit|case|session|hour)|நாள் ஒன்று|ஒரு நாளை|வழக்கு|annual|lakh", around, re.I):
            continue
        for g in m.groups():
            n = int(g.replace(",", "")) if g else 0
            if 5000 <= n <= 250000:
                found.append(n)
    if not found or len(set(found)) > 14:
        return ""
    show = lambda n: "₹" + (f"{n:,}" if n < 100000 else f"{n // 100000},{n % 100000 // 1000:02d},{n % 1000:03d}")
    lo, hi = min(found), max(found)
    return f"{show(lo)} a month" if lo == hi else f"{show(lo)} to {show(hi)} a month"


def age(t):
    ages = [int(a) for a in re.findall(r"(\d{2})\s*[- ]?\s*(?:வயதுக்கு(?! குறையா)|வயதிற்கு(?! குறையா)|வயதுக்குள்|வயதிற்குள்|வயது(?:க்கு)? (?:மிகாமல்|உட்பட்ட|வரை)|years? of age|yrs? of age)", t)]
    ages += [int(a) for a in re.findall(r"(?:upper )?age(?: limit)?\s*[:\-–]?\s*(?:should |must )?(?:not |be |is |exceed |exceeding |below |upto |up to |maximum |less than )*(\d{2})(?!\d|[./-]\d|\s+\d)", t, re.I)]
    ages += [int(a) for a in re.findall(r"வயது வரம்பு[^0-9]{0,12}(\d{2})(?![\d./-]|\s+\d)", t)]
    ages = [a for a in ages if 28 <= a <= 70]
    if not ages or len(set(ages)) > 5:
        return ""
    return f"Up to {max(ages)}" if len(set(ages)) == 1 else f"Up to {min(ages)} to {max(ages)}, depending on the post"


STUDY = [
    ("8th pass", r"(?<!\d)(?:8|எட்டு)\s*(?:th|[\"”'’]|-?\s*ஆம்|-?\s*ம்|-?\s*வது)?\s*(?:std|standard|passed|வகுப்பு)|\b8th\b|VIII\s*(?:th|std)"),
    ("10th pass", r"(?<!\d)10\s*(?:th|[\"”'’]|-?\s*ஆம்|-?\s*ம்|-?\s*வது)?\s*(?:std|standard|passed|pass|வகுப்பு)|\b10th\b|S\.?S\.?L\.?C|பத்தாம் வகுப்பு"),
    ("12th pass", r"(?<!\d)12\s*(?:th|[\"”'’]|-?\s*ஆம்|-?\s*ம்|-?\s*வது)?\s*(?:std|standard|passed|pass|வகுப்பு)|\b12th\b|H\.?S\.?C\b|\+2\b|பன்னிரண்டாம் வகுப்பு|மேல்நிலை"),
    ("ITI", r"\bI\.?T\.?I\b|ஐ\.?டி\.?ஐ"),
    ("Diploma", r"diplom[ao]|டிப்ளமோ|டிப்ளோமா|பட்டய"),
    ("Degree", r"\bgraduate|bachelor|\bdegree|\bB\.?\s?(?:Sc|A|Com|E|Tech|C\.?A|S\.?W|Ed)\b|இளங்கலை|பட்டப்படிப்பு|பட்டம்|பட்டதாரி"),
    ("Master's degree", r"post.?graduat|\bmaster|\bM\.?\s?(?:Sc|A|S\.?W|D|Com)\b|\bPG\b|முதுகலை"),
    ("MBBS", r"M\.?B\.?B\.?S"),
    ("Law degree", r"\bLL\.?B|\bB\.?L\b|advocate|வழக்கறிஞர்|law degree|சட்டப் ?படிப்பு"),
    ("Driving licence", r"driving licen[cs]e|ஓட்டுநர் உரிம|ஒட்\S{2,6} உரிம"),
]


def study(t):
    got = [name for name, rule in STUDY if re.search(rule, t, re.I)]
    if "Law degree" in got:
        got = ["Law degree"]
    return got if len(got) <= 7 else []


def posts(t):
    """Number of posts, only where the notice says it in one clear phrase."""
    n = re.findall(r"(?<![\d./,-])(\d{1,3})\s*(?:\S{0,12}\s){0,2}?(?:காலிப்? ?)?பணியிட(?:ம்|ங்கள்|த்தை|த்திற்கு|ங்களை)", t)
    n += re.findall(r"பணியிடம்\s*[-–]?\s*\(?(\d{1,2})\)?(?![\d./])", t) if not n else []
    n += re.findall(r"(?<![\d./,-])(\d{1,3}) (?:vacanc|vacant post|posts? of)", t, re.I)
    if not n and re.search(r"\b(?:one|single) (?:\(1\) )?(?:vacanc|vacant|post)", t, re.I):
        n = ["1"]
    n = {int(x) for x in n if 0 < int(x) <= 400}
    return n.pop() if len(n) == 1 else 0


def how(t):
    ways = []
    if re.search(r"walk.?in", t, re.I):
        ways.append("walk-in interview")
    if re.search(r"நேரில்|நேரிலோ|நேரடியாக(?:வோ|வும்)|in person|by hand", t, re.I):
        ways.append("in person")
    if re.search(r"தபால்|அஞ்சல் மூல|by (?:speed |registered )?post\b|registered post|speed post", t, re.I):
        ways.append("by post")
    if re.search(r"apply online|online application|through online|இணைய ?வழி|ஆன்லைன்|online மூல", t, re.I):
        ways.append("online")
    if re.search(r"(?:மின்னஞ்சல்|e-?mail) (?:மூல|வாயிலாக)|(?:by|through|via) e-?mail", t, re.I):
        ways.append("by email")
    return ways


def extract(text):
    t = without_form(tidy(text))
    d = {"posts": posts(t), "pay": pay(t), "age": age(t), "study": study(t), "how": how(t)}
    if "depending" in d["age"]:
        d["posts"] = 0  # several kinds of post, so one number would mislead
    if re.search(r"ஒப்பந்த|தற்காலிக|தொகுப்பூதிய|contract|temporary", t, re.I):
        d["term"] = "Contract or temporary"
    if c.subjects(t):
        d["subjects"] = c.subjects(t)  # only used by the search box
    phones = re.findall(r"(?<!\d)(0\d{2,4}[\s-]{1,3}\d{6,8}|[6-9]\d{9})(?!\d)", t)
    if phones:
        d["phone"] = re.sub(r"\s+", " ", phones[0])
    return {k: v for k, v in d.items() if v}


def run(*args, limit=90):
    return subprocess.run(args, capture_output=True, timeout=limit).stdout.decode("utf-8", "replace")


def read_file(url, lang):
    data = c.quick_get(url)
    if data[:4] != b"%PDF" or len(data) > 25_000_000:
        return ""
    with tempfile.TemporaryDirectory() as tmp:
        pdf = os.path.join(tmp, "a.pdf")
        with open(pdf, "wb") as f:
            f.write(data)
        text = run("pdftotext", "-layout", "-l", "5", pdf, "-")
        letters = len(re.findall(r"[A-Za-z\u0b80-\u0bff]", text))
        if letters > 400 and letters > len(re.sub(r"\s", "", text)) * 0.6 and re.search(r"[\u0b80-\u0bff]{3}|\b(?:the|and|for)\b", text):
            return text
        run("pdftoppm", "-r", "170", "-gray", "-l", "3", "-png", pdf, os.path.join(tmp, "p"))
        return "\n".join(run("tesseract", os.path.join(tmp, f), "-", "-l", lang, "--psm", "4") for f in sorted(os.listdir(tmp)) if f.endswith(".png"))


def main():
    began, data = time.time(), c.load("jobs.json", None)
    memory = c.load("details.json", {})
    if not data:
        return
    mine = [j for j in data["jobs"] if j["source"].startswith("district/") and j["places"] and j["places"][0][0] in LANG]
    urls = {j["url"]: j["places"][0][0] for j in mine if j["url"].lower().split("?")[0].endswith(".pdf")}
    todo = [u for u in urls if memory.get(u, {}).get("v") != VERSION and memory.get(u, {}).get("tries", 0) < 3 or memory.get(u, {}).get("v", VERSION) != VERSION]
    hosts = {}
    if not all(map(shutil.which, ("pdftotext", "pdftoppm", "tesseract"))):
        print("Notice reading tools are not installed, so details were not read this time.")
        todo = []

    def one(url):
        if time.time() > began + MINUTES * 60:
            return
        host = url.split("/")[2]
        try:
            if host not in hosts:
                hosts[host] = c.allowed(url)
            text = read_file(url, LANG[urls[url]]) if hosts[host] else ""
            memory[url] = {"v": VERSION, "d": extract(text)}
        except Exception as e:
            memory[url] = {"tries": memory.get(url, {}).get("tries", 0) + 1}
            print(f"Could not read {url}: {type(e).__name__}")

    with ThreadPoolExecutor(4) as pool:
        list(pool.map(one, todo))
    memory = {u: m for u, m in memory.items() if u in urls}
    big = [j for j in data["jobs"] if j["source"] == "notices/listed" and j["last"] and "Panchayat Secretary" in j["title"]]
    added = 0
    for j in mine:
        d = memory.get(j["url"], {}).get("d")
        drive = big and re.search(r"panchayat\s+secretar", j["title"], re.I)
        if drive:  # the same state-wide recruitment, so the same conditions
            j["need"], j["pay"], j["note"] = big[0]["need"], big[0]["pay"], "Apply online at tnrd.tn.gov.in. Details from news reports. Confirm in the notice."
        elif d:
            j["details"] = d
            added += 1
    c.save("details.json", json.dumps(memory, ensure_ascii=False, indent=0))
    c.save("jobs.json", json.dumps(data, ensure_ascii=False).replace('}, {"id"', '},\n{"id"'))
    print(f"Read {len(todo)} new notices. {added} of {len(mine)} Tamil Nadu notices have details.")


if __name__ == "__main__":
    main()
