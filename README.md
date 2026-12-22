# gdoc-surgical

**Let your AI change one line of a shared Google Doc without wiping what your teammates wrote.**

For people who let an AI agent, such as Claude Code or Codex, keep plans, specs and sign-off tables in Google Docs that others edit too.

[![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)
[![Version 2.0.0](https://img.shields.io/badge/version-2.0.0-green.svg)](CHANGELOG.md)
[![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-blue.svg)](#60-second-start)

![Illustration of one shared document, two panels. Left, before: a colleague is typing a new risk line, and a comment sits on the budget line. Right, after: the agent changed one table cell from Open to Done and the launch date from 5 March to 9 March. The colleague's new line, the comment and the rest of the document are as they were.](docs/hero.gif)

## The problem

Sam and an AI agent draft a launch plan in the morning. In the afternoon Dina adds a risk line to it and leaves a comment. Later Sam asks the agent to move the date. The agent writes the whole document back from its morning copy and says "Done".

Dina's line is gone, because it was not in that copy. Her comment lost the text it was pinned to. Nothing warned anyone.

**gdoc-surgical never writes a new copy.** It reads the live document and changes only the sentence, cell or row you name.

## Install

<!-- install:start -->
```text
Claude Code                   claude plugin install gdoc-surgical --marketplace BrianArfi/gdoc-surgical
Codex, Cursor and 40+ agents  npx skills add BrianArfi/gdoc-surgical
claude.ai                     download gdoc-surgical.zip from https://github.com/BrianArfi/gdoc-surgical/releases/latest and upload it at claude.ai/customize/skills
```
<!-- install:end -->

The tool calls Google's servers. An agent that runs in a sandbox needs network access to them.

Then say:

- "In this doc, change the launch date from 5 March to 9 March." (with the link)
- "Mark the Payments risk as Done in the risk table."
- "Add a v1.2 row to the revision history: 16 February, New dates."

## 60 second start

No account and nothing to install besides Python 3.9 or newer. `demo` is a sample document in a built-in simulation of Google Docs, saved on your computer.

```bash
git clone https://github.com/BrianArfi/gdoc-surgical
cd gdoc-surgical
python skills/gdoc-surgical/scripts/gdoc.py demo
python skills/gdoc-surgical/scripts/gdoc.py set-cell demo --table 0 --row Pilot --col Date --with "26 February" --expect "19 February"
python skills/gdoc-surgical/scripts/gdoc.py undo demo
```

For your own documents, sign in once with `gdoc.py auth`. It needs a free Google Cloud OAuth client: [setup guide](skills/gdoc-surgical/references/setup.md). Then check with `gdoc.py doctor DOC`.

## What you can do

`gdoc.py` means `python skills/gdoc-surgical/scripts/gdoc.py`. `DOC` is the document link, its id, a short alias, or `demo`.

| You want to | Type |
| :-- | :-- |
| See the shape of a long document | `gdoc.py outline DOC` |
| Find a sentence | `gdoc.py find DOC "5 March"` |
| Read one section only | `gdoc.py read DOC --section "Risks"` |
| Fix one line | `gdoc.py replace DOC --find "two week pilot" --with "three week pilot"` |
| Update one table cell | `gdoc.py set-cell DOC --table 1 --row "Payments" --col "Status" --with "Done"` |
| Log a new version | `gdoc.py add-row DOC --table 2 --cells "v1.2\|16 February\|New dates"` |
| Add a bullet to a section | `gdoc.py insert DOC --section "Risks" --md "- A new risk"` |
| Link a reference | `gdoc.py link DOC --find "refund policy" --url "https://example.com/policy"` |
| Make several changes at once | `gdoc.py apply DOC ops.json` |
| Rewrite a lot, in your editor | `gdoc.py pull DOC -o doc.md`, edit, `gdoc.py push doc.md` |
| Answer a review comment | `gdoc.py comments DOC`, then `gdoc.py comments reply DOC 1 --text "Done" --resolve` |
| Take back your last write | `gdoc.py undo DOC` |

Add `--dry-run` to any write to see it without sending it. Every command: [commands](skills/gdoc-surgical/references/commands.md). Real jobs: [recipes](skills/gdoc-surgical/references/recipes.md).

![A terminal runs gdoc.py demo on the built-in sample document: it prints the outline, replaces "two week pilot" with "three week pilot", sets one risk cell from Open to Done, and takes that last write back with undo.](docs/demo.gif)

<sub>Real output of `demo`.</sub>

## Measured

What an agent reads plus writes for one change, in estimated tokens (characters / 4):

| Job | gdoc-surgical | Read the whole document, write it back | Times fewer |
| :-- | --: | --: | --: |
| Fix one line, document of about 40 pages | 83 | 54,115 | 652 |
| Update one table cell, same document | 105 | 54,114 | 515 |
| Add a section, same document | 591 | 54,131 | 92 |
| Fix one line, two page document | 83 | 700 | 8 |

Made-up documents in the built-in simulation, 22 December 2026. The instructions in SKILL.md, about 900 tokens read once per session, are not counted. Repeat it with `python tests/bench_tokens.py`.

Version 1.0.0 told the agent to read the whole document before every write: 27,577 tokens for the first job (332 times more) and 27,562 for the second (262 times more). `--v1` measures that too, in a git clone.

## How it works

1. **Read the live document.** `outline`, `find` and `read` show only the part that is needed.
2. **Aim.** Several matches are listed and nothing is written. `--expect` names text that must be in the target, so a moved row fails instead of changing someone else's.
3. **Send a small edit.** Only the named parts go to the Google Docs API, tied to the revision that was read. If the document changed meanwhile, the edit is planned again on the new text.
4. **Check.** The result is read back. A write ends with an `OK` line and the document link, or an error that says what to type next.

`push` compares three versions: the one you pulled, your file and the live one. It sends only your changes. A passage changed on both sides is not written, and you see both versions.

## What it runs, sends and keeps

- **Runs:** Python scripts on your computer, standard library only. `gcloud` only if you pass `--auth gcloud`.
- **Sends:** your requests to Google only (Docs, Drive for comments, sign-in). No other server, no telemetry.
- **Asks for:** permission to read and edit your Google Docs. `auth --with-comments` also asks for full Drive access, because Google's comments API is part of Drive.
- **Keeps:** tokens in `.config/gdoc-surgical` and undo history, snapshots and backups (they hold document text) in `.cache/gdoc-surgical`, both in your home folder.

Details: [SECURITY.md](SECURITY.md).

## Limits

- **The test suite runs against a simulated Google Docs server. A live run on a real document is still open.**
- It edits existing Google Docs only. It does not make documents, and does not work on Sheets or Slides.
- Edits are written directly, not as suggestions.
- A checklist is read and written with empty boxes. Google's API does not show or set the tick.
- A comment pinned to the exact words you replace can come loose.
- `undo` covers the last 10 writes per document from this computer, and refuses when that place was edited since. A restored table row or column loses its cell colours and widths.
- `push` cannot add or remove table columns. Use `add-col` and `delete-col`.

## FAQ

**Do I need to code?**
No, but the first sign-in takes a few steps in Google Cloud Console and a terminal. After that you ask your agent in plain words.

**What if someone types while the agent works?**
The write is tied to the revision that was read. On a change, the edit is planned again. If the target is gone, nothing is written.

**Can it bring back text another tool deleted?**
No. Use **File, Version history** in Google Docs.

**Can I use two Google accounts?**
Yes. Add `--account work` to `auth` and to later commands.

**Is it free?**
Yes, Apache-2.0. The Google Cloud client it needs is free to create.

## Coming from 1.0

`gdoc_surgical.py` and the old command names still work. One change to know: `replace` with several matches now needs `--all`. See the [CHANGELOG](CHANGELOG.md).

## Related skills

- [deck-visuals](https://github.com/BrianArfi/deck-visuals): write a short text file (74 lines for nine slides), get a deck that shows ideas as pictures
- [ai-prototype-kit](https://github.com/BrianArfi/ai-prototype-kit): describe screens in plain text, get a clickable prototype or a page to share
- [artifact-comments](https://github.com/BrianArfi/artifact-comments): pin comments to the exact spot on any HTML page
- [animated-readme](https://github.com/BrianArfi/animated-readme): a README people get in ten seconds, with GIFs rendered from HTML
- [voiceprint](https://github.com/BrianArfi/voiceprint): measure how you really write, hold every AI draft to it
- [id-voice-gate](https://github.com/BrianArfi/id-voice-gate): catch AI Indonesian that reads like a translation

All seven: https://github.com/BrianArfi/skills

## Licence

Apache-2.0. See [LICENSE](LICENSE) and [NOTICE](NOTICE).
