"""Jobs posted by local employers, kept as GitHub issues, checked automatically.

An employer fills post.html, which opens a GitHub issue titled "Job post: ...".
Each post is checked by rules below and published without anyone approving it.
It is left out when it asks applicants for money, has links, has no valid way
to apply, names an unknown place, comes from someone with more than 5 posts,
or is reported by 2 different people ("Report: post:N" issues). The owner can
still force a post on ("approved" label) or off ("blocked" label, or close it).
The poster gets one comment saying whether the post is shown, and why not.
Writes posts.json.
"""
import datetime as dt
import json
import os
import re
import urllib.request

REPO = os.environ.get("GITHUB_REPOSITORY", "rejinrenganathan/ekclick")
TOKEN = os.environ.get("GITHUB_TOKEN", "")
TRUSTED = {"OWNER", "MEMBER", "COLLABORATOR"}
MONEY = re.compile(r"(?<![a-z])(?:fees?|deposit|registration (?:charges?|amount|money)|processing (?:fees?|charges?)|advance (?:payment|amount|money)|refundable|pay (?:rs\.?|₹|inr)|send (?:rs\.?|₹|money)|upi|paytm|gpay|phonepe|கட்டணம்|டெபாசிட்|முன்பணம்|வைப்புத்தொகை)(?![a-z])", re.I)
LINKS = re.compile(r"https?://|www\.|\.(?:com|in|net|org|xyz|link|ly)/", re.I)
MAX_POSTS = 5
DAYS = 45
FIELDS = ["Job title", "Business name", "State", "District", "Area or town", "Kind of work",
          "Salary per month", "Experience", "Qualification", "Openings", "Last date",
          "Phone", "WhatsApp", "Email", "How to apply", "Details"]
CATEGORIES = [c[0] for c in json.load(open("jobs.json"))["categories"]] if os.path.exists("jobs.json") else []
DISTRICTS = {s: [x.split("=")[0].strip() for x in v.split(",") if x.strip()]
             for s, v in json.load(open("districts.json")).items()}


def api(path, method="GET", data=None):
    req = urllib.request.Request("https://api.github.com/repos/" + REPO + path, method=method,
                                 data=json.dumps(data).encode() if data else None,
                                 headers={"Accept": "application/vnd.github+json", "User-Agent": "ekclick-posts",
                                          **({"Authorization": "Bearer " + TOKEN} if TOKEN else {})})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def fields(body):
    out, key = {}, None
    for line in (body or "").replace("\r", "").split("\n"):
        m = re.match(r"###\s+(.+?)\s*$", line)
        if m:
            key = m.group(1) if m.group(1) in FIELDS else None
            if key:
                out[key] = ""
        elif key:
            out[key] += line + "\n"
    return {k: v.strip() for k, v in out.items() if v.strip() and v.strip() != "_No response_"}


def short(t, n):
    t = re.sub(r"[\x00-\x08\x0b-\x1f]", "", t).strip()
    return t[:n].rstrip()


def digits(t):
    d = re.sub(r"\D", "", t or "")
    if len(d) == 12 and d.startswith("91"):
        d = d[2:]
    return d if len(d) == 10 and d[0] in "6789" else ""


def problem(issue):
    """Why a post can't be shown automatically, or ''."""
    f = fields(issue["body"])
    text = " ".join(v for k, v in f.items() if k != "Salary per month")
    if MONEY.search(text):
        return "it mentions money, fees or deposits from applicants. EkClick never shows jobs that ask job seekers to pay"
    if LINKS.search(text):
        return "it contains a web link. Please give a phone, WhatsApp, email or address instead"
    if not post(issue):
        return "the job title, business name, state or a way to apply is missing or not valid"
    return ""


def post(issue):
    f = fields(issue["body"])
    title, firm, state = short(f.get("Job title", ""), 90), short(f.get("Business name", ""), 90), f.get("State", "").strip()
    if not title or not firm or state not in DISTRICTS:
        return None
    district = f.get("District", "").strip()
    district = district if district in DISTRICTS[state] else ""
    made = issue["created_at"][:10]
    last = f.get("Last date", "").strip()
    last = last if re.fullmatch(r"20\d\d-\d\d-\d\d", last) else ""
    until = last or (dt.date.fromisoformat(made) + dt.timedelta(days=DAYS)).isoformat()
    email = f.get("Email", "").strip()
    email = email if re.fullmatch(r"[^@\s<>\"']+@[^@\s<>\"']+\.[a-zA-Z]{2,}", email) else ""
    contact = {"phone": digits(f.get("Phone")), "wa": digits(f.get("WhatsApp")), "email": email,
               "how": short(f.get("How to apply", ""), 300)}
    if not any(contact.values()):
        return None
    years = re.match(r"\d+", f.get("Experience", ""))
    area = short(f.get("Area or town", ""), 60)
    return {"id": "post:%d" % issue["number"], "source": "post", "kind": "Company", "title": title, "company": firm,
            "location": ", ".join(x for x in [area, district, state] if x), "places": [[state, district]],
            "category": f.get("Kind of work") if f.get("Kind of work") in CATEGORIES else "",
            "mode": "On site", "years": int(years.group()) if years else (0 if "fresher" in f.get("Experience", "").lower() else None),
            "pay": short(f.get("Salary per month", ""), 40), "need": short(f.get("Qualification", ""), 60),
            "date": made, "last": last, "until": until, "url": issue["html_url"],
            "post": {**contact, "openings": short(f.get("Openings", ""), 10), "details": short(f.get("Details", ""), 800)}}


def main():
    try:
        old = {p["id"]: p for p in json.load(open("posts.json"))["posts"]}
    except Exception:
        old = {}
    if TOKEN:
        try:
            api("/labels", "POST", {"name": "approved", "color": "1a7f37", "description": "Show this job post on EkClick"})
        except Exception:
            pass
    issues, reports, page = [], {}, 1
    while page < 20:
        got = api("/issues?state=open&per_page=100&page=%d" % page)
        for i in got:
            if "pull_request" in i:
                continue
            if i["title"].lower().startswith("job post"):
                issues.append(i)
            m = re.match(r"report:?\s*post:?\s*(\d+)", i["title"], re.I)
            if m:
                reports.setdefault(int(m.group(1)), set()).add(i["user"]["login"])
        if len(got) < 100:
            break
        page += 1
    try:
        told = json.load(open("posts.json")).get("told", {})
    except Exception:
        told = {}
    today, out, count = dt.date.today().isoformat(), [], {}
    for i in sorted(issues, key=lambda i: i["number"]):
        n, who = i["number"], i["user"]["login"]
        labels = {l["name"].lower() for l in i["labels"]}
        owner = i.get("author_association") in TRUSTED
        count[who] = count.get(who, 0) + 1
        if "blocked" in labels:
            why = "it was removed by EkClick"
        elif owner or "approved" in labels:
            why = "" if post(i) else "the job title, business name, state or a way to apply is missing or not valid"
        elif len(reports.get(n, set()) - {who}) >= 2:
            why = "people reported it"
        elif count[who] > MAX_POSTS:
            why = "you already have %d posts open. Close old ones that are filled" % MAX_POSTS
        else:
            why = problem(i)
        p = None if why else post(i)
        if p and p["until"] < today:
            p, why = None, "its last date has passed"
        if p:
            out.append(p)
        say = "shown" if p else why
        if TOKEN and told.get(str(n)) != say:
            text = ("Thank you. Your job is now shown on EkClick in %s until %s. Close this issue when the job is filled." % (p["location"], dt.date.fromisoformat(p["until"]).strftime("%d %b %Y"))
                    if p else "Your job is not shown on EkClick because %s. Edit the post to fix it and it is checked again." % why)
            try:
                api("/issues/%d/comments" % n, "POST", {"body": text})
                told[str(n)] = say
            except Exception as e:
                print("could not comment on", n, e)
    out.sort(key=lambda p: p["date"], reverse=True)
    json.dump({"updated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "posts": out, "told": told},
              open("posts.json", "w"), ensure_ascii=False, indent=0)
    print("posts shown:", len(out), "of", len(issues), "open job post issues")


if __name__ == "__main__":
    main()
