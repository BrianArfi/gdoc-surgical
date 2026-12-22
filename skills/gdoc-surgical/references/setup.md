# Sign-in and setup

You need this once. It takes a Google account and a free Google Cloud project.
The project is only your own "app registration": Google requires one before any
program may touch your documents. To try the tool without it: `gdoc.py demo`.

`gdoc.py` means `python SKILL_DIR/scripts/gdoc.py`. Check Python with
`python --version` (3.9 or newer).

## Step by step

1. Create a project (any name): https://console.cloud.google.com/projectcreate
2. Enable the Google Docs API in that project:
   https://console.cloud.google.com/flows/enableapi?apiid=docs.googleapis.com
3. Set up the consent screen (app name, your email):
   https://console.cloud.google.com/auth/branding
   - Company or school account: choose **Internal**.
   - Personal account: choose **External**, then publish the app to
     **In production**. In "Testing", the sign-in stops working after 7 days.
4. Create a client of type **Desktop app**: https://console.cloud.google.com/auth/clients
5. Download its JSON file into your Downloads folder.

Then sign in:

```bash
gdoc.py auth
```

It uses the newest `client_secret*.json` that reached Downloads in the last hour.
Without one it waits up to 10 minutes at a terminal. Started by an agent it
prints the steps and stops, so run it again when the file is there.
Then it opens a Google page. "Google hasn't verified this app" is expected for your
own app: choose Advanced, then continue. To name the file yourself:
`auth --client FILE`. On a remote machine: `auth --no-browser`, open the printed
link, and paste back the address the browser ends on.

Check it (replace `demo` with your document link):

```bash
gdoc.py doctor demo
```

## The two permissions

| Command | Permission | Why |
| :-- | :-- | :-- |
| `auth` | `documents`: read and edit your Google Docs | All editing |
| `auth --with-comments` | also `drive`: full Drive access | Google's comments API is part of Drive |

`drive` can reach every file in your Drive. The tool uses it only to read,
answer and resolve comments. Skip it if you do not need comments. For the
second one, also enable the Drive API:
https://console.cloud.google.com/flows/enableapi?apiid=drive.googleapis.com

## More accounts, other ways in

- `--account work` on `auth` and on every command keeps a second sign-in.
- `--token FILE` names a token file. `GDOC_SURGICAL_TOKEN` does the same.
- `GDOC_ACCESS_TOKEN` passes a ready access token.
- `--auth gcloud` uses the token of the gcloud program. Set `GDOC_PROJECT` to
  your project id.
- **Service account** (for servers): the tool does not sign service account
  keys itself. Get an access token for it with your Google tooling, pass it in
  `GDOC_ACCESS_TOKEN`, and share the document with the service account's email
  as an editor.

## Where files are kept

| What | Where |
| :-- | :-- |
| Sign-in tokens, client file copy, aliases | `.config/gdoc-surgical` in your home folder (or `GDOC_SURGICAL_HOME`) |
| Undo history, pull snapshots, backups, demo document | `.cache/gdoc-surgical` in your home folder (or `GDOC_SURGICAL_CACHE`) |
| Pulled Markdown files | where you saved them |

The cache holds text of your documents. Treat both folders as private.

## Remove everything

1. Delete the two folders above and any pulled files.
2. Delete the downloaded `client_secret*.json`.
3. In Google Cloud Console, delete the client, or the whole project.
4. To withdraw the app's access, remove it at https://myaccount.google.com/permissions.
   Check the name first: removing it ends every sign-in that uses that client,
   also other tools that share it.

To forget just one account, delete its token file.

## Common errors

| Message | Do |
| :-- | :-- |
| The API is not enabled | Open the link in the message, press Enable |
| No access to this document | Ask the owner for edit rights, or use the right `--account` |
| Google rejected the sign-in | `gdoc.py auth` again |
| Google no longer accepts this OAuth client | Its secret was replaced or Google deleted it. Repeat step 4 and 5, then `gdoc.py auth --client FILE` |
| Comments need one more permission | `gdoc.py auth --with-comments` |
