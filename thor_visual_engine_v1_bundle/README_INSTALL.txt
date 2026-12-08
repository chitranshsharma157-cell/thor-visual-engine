THOR VISUAL ENGINE V1 — INSTALLATION
====================================

This bundle adds a manual GitHub Actions workflow that renders a PUBLIC website
in an isolated Chromium browser and saves desktop/mobile screenshots plus JSON
and Markdown evidence as a short-lived workflow artifact.

FILES
-----
1) .github/workflows/visual_audit.yml
2) runner/visual_audit.py

ADD THEM TO YOUR PUBLIC REPOSITORY
----------------------------------
Keep the exact folders and paths shown above. In GitHub, open the repository and
use Add file > Create new file. Create the workflow file at:
  .github/workflows/visual_audit.yml
Then create the Python runner at:
  runner/visual_audit.py
Copy each file's complete contents from this bundle into the matching GitHub file
and commit to the main branch. (Alternatively, upload the two files while
preserving these folder paths.)

RUN A FIRST MANUAL TEST
-----------------------
1) Open the repository's Actions tab.
2) Select "Thor Visual Website Audit".
3) Choose "Run workflow".
4) Enter a public URL such as https://www.wikipedia.org/.
5) Enter a unique audit ID such as test-001.
6) Run the workflow and wait for it to complete.
7) Open the completed run and download the artifact named:
   thor-visual-audit-RUN_ID

IMPORTANT SAFETY NOTES
----------------------
- Only audit public HTTP/HTTPS websites. No login or credentials are supported.
- The browser executes the page's normal JavaScript in an isolated, short-lived
  GitHub-hosted runner so it can render the page. Do not use this on private or
  sensitive sites.
- It does not click links, submit forms, purchase items, or change website data.
- DNS/IP checks block common private/local destinations, but are defense-in-depth,
  not a guarantee against every network-routing technique.
- This repository is public. Treat workflow logs and uploaded screenshots/reports
  as public. The artifact retention is set to one day; download it promptly.
- Query strings and URL fragments are removed from the generated report to avoid
  publishing common URL-based secret values; do not submit secret or private URLs.
- Standard GitHub-hosted runners are free for public repositories under GitHub's
  published Actions policy, but account-level policy and service terms can change.
- This is a manual test engine only. It does NOT yet connect to the Telegram bot.
  Bot integration and a separate least-privilege token are a later step.

REQUIREMENTS
------------
No Wispbyte changes are needed for this first manual workflow test.
