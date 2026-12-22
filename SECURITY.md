# Security

## What the scripts can touch

- **Network:** only Google: `docs.googleapis.com`, `www.googleapis.com` (Drive,
  for comments), and Google's sign-in addresses (`accounts.google.com`,
  `oauth2.googleapis.com`). There is no server of this project and no telemetry.
- **Google account:** `auth` asks for the Docs permission, which can edit every
  Google Doc you can edit. `auth --with-comments` adds full Drive access.
- **Your computer:** token files and aliases in `.config/gdoc-surgical`, and
  document text (undo history, pull snapshots, backups) in `.cache/gdoc-surgical`,
  both in your home folder. Markdown files where you save them.
- **Sign-in:** `auth` looks for `client_secret*.json` in your Downloads folder,
  opens a browser and listens on `127.0.0.1` for the answer.
- **Other programs:** `gcloud` only when you pass `--auth gcloud`.

## Report a problem

Use GitHub's private report: the **Security** tab of this repository, then
**Report a vulnerability**. Please do not open a public issue, and do not attach
tokens, client files or private documents.
