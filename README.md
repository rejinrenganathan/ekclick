# ekclick
## Job posts from local employers

`post.html` lets a shop, school or company post a job. It opens a GitHub issue titled "Job post: …".
A post appears on the site when the repo owner wrote the issue, or added the `approved` label to it.
Closing the issue removes the post. `posts.py` (run by `.github/workflows/posts.yml` on every issue change)
writes `posts.json`. To receive posts on WhatsApp, put the owner's number in `OWNER_WHATSAPP` in `post.html`.

Posts are now checked automatically by `posts.py` (no money requests, no links, a valid way to apply,
at most 5 open posts per person, hidden after 2 reports). Labels `approved` and `blocked` still override.

## Employer websites from Web Data Commons

`wdc.py` (monthly, `.github/workflows/wdc.yml`) reads the Web Data Commons JobPosting data set,
keeps websites whose job pages are in an Indian district and are not job portals, and writes
`wdc_hosts.json`. `employers.py` visits those websites like the ones found on the map.
