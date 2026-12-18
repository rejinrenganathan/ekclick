"""Jobs posted by local employers, kept as GitHub issues.

An employer fills post.html. It opens a GitHub issue titled "Job post: ...",
either from the employer's own account or, through WhatsApp, from the owner's.
A post is shown when the owner wrote the issue or added the "approved" label.
Posts approved by label are copied once, so later edits by the employer don't
change what is shown; remove and add the label again to take a new copy.
Closing the issue removes the post. Writes posts.json.
"""
import datetime as dt
import json
import os
import re
import urllib.request

REPO = os.environ.get("GITHUB_REPOSITORY", "rejinrenganathan/ekclick")
TOKEN = os.environ.get("GITHUB_TOKEN", "")
TRUSTED = {"OWNER", "MEMBER", "COLLABORATOR"}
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
    issues, page = [], 1
    while page < 20:
        got = api("/issues?state=open&per_page=100&page=%d" % page)
        issues += [i for i in got if "pull_request" not in i and i["title"].lower().startswith("job post")]
        if len(got) < 100:
            break
        page += 1
    today, out = dt.date.today().isoformat(), []
    for i in issues:
        owner = i.get("author_association") in TRUSTED
        labelled = any(l["name"].lower() == "approved" for l in i["labels"])
        if not owner and not labelled:
            continue
        p = post(i) if owner or "post:%d" % i["number"] not in old else old["post:%d" % i["number"]]
        if p and p["until"] >= today:
            out.append(p)
    out.sort(key=lambda p: p["date"], reverse=True)
    json.dump({"updated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "posts": out},
              open("posts.json", "w"), ensure_ascii=False, indent=0)
    print("posts shown:", len(out), "of", len(issues), "open job post issues")


if __name__ == "__main__":
    main()
