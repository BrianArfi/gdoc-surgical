# Changelog

All notable changes to gdoc-surgical are recorded here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and the project uses [Semantic Versioning](https://semver.org/).

`python3 gdoc_surgical.py --changelog` lists the versions below;
`--changelog full` prints this file.

## [2.0.0]

### Added
- `outline`, `find` and `read` by section, table or text around a phrase, so an agent reads only the part it needs. `--json` on read commands.
- Every tab, header, footer and footnote can be read and edited.
- `insert` (Markdown in), `add-col`, `delete-col`, `delete`, `style`, `link`, `image`.
- `apply`: many operations from a JSON file, written as one batch.
- `pull`, `diff` and `push`: edit a local Markdown file, then send only your changes. Edits that other people made meanwhile are kept. A passage changed on both sides is a conflict and is not written.
- `undo` takes back the last write made from this machine, also when it added or removed table rows.
- `comments`, `comments reply` and `comments resolve`. They need `auth --with-comments`.
- `doctor`, `alias`, `demo` (a sample document in a built-in emulator, no account needed).
- `--dry-run` on every command that writes. After a write the result is read back and checked.
- `--md @notes.md` takes the text from a file, `--md -` from standard input. `--with` and `--text` take a file too.
- A `NOTE` after a write names Markdown that a Google Doc cannot show, such as quotes, rules and ticked boxes.
- Sign-in without extra packages, `--no-browser`, `--auth gcloud`, `GDOC_ACCESS_TOKEN`.
- Plugin manifests, a `VERSION` file and reference pages.

### Changed
- An edit no longer starts with reading the whole document. One line in a document of about 40 pages takes an agent 83 tokens to read and write, down from 27,577 (`python tests/bench_tokens.py --v1`).
- The command line is now `skills/gdoc-surgical/scripts/gdoc.py DOC`. Python standard library only, nothing to `pip install`.
- `gdoc_surgical.py` still works and forwards to it. Old command names and flags keep working.
- What to type for old commands:

| 1.0 | 2.0 | Note |
| :-- | :-- | :-- |
| `replace --id ID --find A --with B` | `replace ID --find A --with B --all` | Without `--all`, several matches are now listed and nothing is written |
| `linkify --id ID --find A --url U` | `link ID --find A --url U --all` | The old name still works |
| `append --id ID --text T` | `insert ID --end --md T` | The old name still works |
| `insert-table --id ID --rows R` | `add-table ID --rows R` | The old name still works |
| `insert-row --id ID --cells C` | `add-row ID --cells C` | The old name still works |
| `read`, `list-tables`, `set-cell`, `delete-row`, `auth` | the same | `--id ID` or just `ID` |

- `read` of a long document without a scope prints the outline. Use `--all` for the whole text.
- A flag that a command does not use is refused. Before, it was accepted and did nothing.
- `insert-row` with more values than columns is refused. 1.0 dropped the extra ones.
- `**bold**` or `[text](url)` in a plain text field such as `--with` is refused, because readers would see the marks. `--literal` writes it anyway.
- Sign-in asks only for the Docs permission. `--with-comments` adds full Drive access. Old tokens still work.

### Fixed
- Documents with several tabs: 1.0 read only the first tab, but `replace` changed all of them and counted one.
- A person editing between the read and the write made 1.0 write in the wrong place. Writes now require the revision that was read.
- An emoji or other wide character before the target shifted the edit.
- Images, smart chips, footnote marks and page breaks made `linkify` mark the wrong letters.
- A table write was two steps and could leave an empty row or table behind. It is one step now.
- Headers, footers and footnotes were invisible.
- `replace` changed every match without asking.
- Replacing a sentence removed bold, links and comment anchors inside it. Only the words that differ change now.
- Curly quotes and non-breaking spaces made a correct `--find` fail.

## [1.0.0] - 2026-09-22
<!-- source: git commit 29c8b59 "gdoc-surgical: edit a Google Doc in place instead of overwriting it" (2026-09-22 13:18 +0700), the initial and only commit. No git tag or GitHub release exists; 1.0.0 labels this first public cut. -->

### Added
- Targeted, in-place edits to a Google Doc, so hand edits, comments, images and sharing survive: `read`, `list-tables`, `replace`, `linkify`, `append`, `insert-table`, `insert-row`, `set-cell` and `delete-row`.
- `auth` command and named token profiles (`--account`, `--token`, `GDOC_SURGICAL_TOKEN`).
- Guards against a shifted index: `--expect` on `delete-row` and `set-cell`, and an occurrence count before `replace` writes (exit 2 on zero matches).
- A revision table cannot go backwards: a version at or below one already present is refused unless `--allow-version-regression` is passed.
- A write is reported as success only once a document id comes back.
- `SKILL.md` for agent harnesses, offline tests in `tests/test_gdoc_surgical.py`, MIT license.

[2.0.0]: https://github.com/BrianArfi/gdoc-surgical/compare/29c8b59...v2.0.0
[1.0.0]: https://github.com/BrianArfi/gdoc-surgical/commit/29c8b59
