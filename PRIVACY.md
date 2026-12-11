# Privacy

Plugin Grade runs on your own computer. It has no server of its own and collects nothing.

- **What it reads.** The plugin folders you point it at, and your Codex login (`~/.codex/auth.json`), which
  it uses only to start Codex sessions and to show which account a sign-in uses. It never copies the
  login anywhere else.
- **What it sends.** Grading runs are ordinary Codex sessions on your login, so your test prompts and the
  plugin's files go to OpenAI the same way any Codex session does, under OpenAI's terms. Plugin Grade
  sends nothing to anyone else.
- **What it stores.** Run results under each plugin's `.plugin-grade/` folder, and web sign-ins under
  `~/.plugin-grade/` (file mode 0600). Delete those folders to remove them.
- **The hosted page.** https://plugin-grade.vercel.app is a static page. It talks only to the grader on
  your own computer (127.0.0.1); its security policy blocks any other address. It has no analytics or
  cookies. Vercel, which serves the page, keeps its usual request logs.

Questions: open an issue at https://github.com/adamma1024/plugin-grade/issues.
