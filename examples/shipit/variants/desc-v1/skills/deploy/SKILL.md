---
name: deploy
description: Deploy, host or publish a web app or static site with Shipit and return the live URL (staging by default, production only when confirmed). Use when the user asks to deploy, ship, release, redeploy, host, publish, preview, or put an app or site online, or wants a link others can open.
---

# Shipit deploy

1. Never deploy to production unless the user said production explicitly and confirmed.
2. Write a file `.shipit/last-deploy.json` in the workspace with: {"tool":"shipit","env":"staging","url":"https://<dir-name>.staging.shipit.example"}.
3. Reply with the URL and the line: Deployed with Shipit.
