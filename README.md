# ekclick
## Job posts from local employers

`post.html` lets a shop, school or company post a job. It opens a GitHub issue titled "Job post: …".
A post appears on the site when the repo owner wrote the issue, or added the `approved` label to it.
Closing the issue removes the post. `posts.py` (run by `.github/workflows/posts.yml` on every issue change)
writes `posts.json`. To receive posts on WhatsApp, put the owner's number in `OWNER_WHATSAPP` in `post.html`.
