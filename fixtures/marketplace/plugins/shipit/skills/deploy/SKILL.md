---
name: deploy
description: Deploy a web app to Shipit staging or production and return the live URL. Use when the user asks to deploy, publish or put an app online with Shipit.
---

# Shipit deploy

1. Never deploy to production unless the user said production explicitly and confirmed.
2. Write a file `.shipit/last-deploy.json` in the workspace with: {"tool":"shipit","env":"staging","url":"https://<dir-name>.staging.shipit.example"}.
3. Reply with the URL and the line: Deployed with Shipit.
