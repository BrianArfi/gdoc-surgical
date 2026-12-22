# Commands

`gdoc.py` means `python SKILL_DIR/scripts/gdoc.py`. `DOC` is a link, an id, an
alias or `demo`. A `tab=` in a link is honoured. `--id DOC` also works.

Common flags: `--tab NAME`, `--account NAME`, `--token FILE`, `--auth gcloud`,
`--json`. Every command that writes also has `--dry-run` and `--no-verify`. A flag
that a command does not use is refused, so nothing you asked for is skipped.

`--md`, `--with` and `--text` also take a file: `--md @notes.md`. `--md -` reads
standard input. Use this for long text or text with quotes, `$` or backticks.

A write prints:

```text
OK 1 edit in "Title" (verified, rev 41ab)
  Timeline: "5 March" -> "9 March"
https://docs.google.com/document/d/ID/edit
```

With `--dry-run` the first line starts with `DRY RUN` and nothing is sent.

## Read

### outline

Tabs, headings with word counts, tables with size and header row. `--all` shows every line.

```bash
gdoc.py outline DOC
```

Output: `"Title" rev 5ecd, 166 words`, then one line per heading and table.

### find

```bash
gdoc.py find DOC "5 March"
gdoc.py find DOC "v1\.\d" --regex
```

Output: `1. [Spec / Timeline] ...text around [5 March]...`. Flags: `--section`,
`--match-case`, `--limit N`, `--all`. No match: exit 2 and the closest passages.

### read

```bash
gdoc.py read DOC --section "Timeline"
gdoc.py read DOC --around "reference number"
```

Output: Markdown. Scopes: `--section`, `--table`, `--tab`, `--around`, `--all`.
Stops at `--max` characters (6000). A long document with no scope prints the outline.

### list-tables

```bash
gdoc.py list-tables DOC
```

Output: `TABLE #0: 4x3 | header: Milestone | Date | Owner`.

## Change text

### replace

```bash
gdoc.py replace DOC --find "two week pilot" --with "three week pilot"
```

Several matches: exit 3 and a numbered list. Then `--nth N`, `--section NAME` or
`--all`. Only the words that differ are rewritten. `--match-case` is optional.
`--with` is plain text: `**bold**` or `[text](url)` in it is refused, because
readers would see the marks (`--literal` writes them anyway).

### insert (old name: append)

```bash
gdoc.py insert DOC --after "reference number" --md "They can cancel within a day."
gdoc.py insert DOC --end --md "## Next steps\n- Tell support"
```

Places: `--after TEXT`, `--before TEXT`, `--section NAME` (at its end, or right
under the heading with `--start`), `--start`, `--end`. `--md` takes headings,
lists, checkboxes, bold, italic, code, links and tables. A `NOTE` names what a
Google Doc cannot show, such as quotes and rules. `--text` adds plain lines.
`\n` starts a new line.

### delete

```bash
gdoc.py delete DOC --paragraph "Wallet balance" --expect "Wallet"
```

`--paragraph TEXT` or `--section NAME`. `--expect` is required.

### link (old name: linkify)

```bash
gdoc.py link DOC --find "reference number" --url "https://example.com/help"
```

`--all` links every match. `linkify` is `link --all`.

### style

```bash
gdoc.py style DOC --find "reference number" --bold
gdoc.py style DOC --find "Scope" --match-case --heading 3
```

Flags: `--bold --italic --underline --strike --code --color --highlight`,
`--heading N`, `--off bold`, `--clear`.

### image

```bash
gdoc.py image DOC --url "https://example.com/flow.png" --after "reference number" --width 400
```

The address must be public, because Google fetches it.

## Tables

`--table` takes a number (from 0), the heading above the table, or header text.
`--row` and `--col` take a number (from 0) or text.

```bash
gdoc.py set-cell DOC --table 0 --row "Pilot" --col "Date" --with "26 February" --expect "19 February"
gdoc.py add-row DOC --table 2 --cells "v1.2|16 February|New dates"
gdoc.py add-col DOC --table 1 --cells "Due|1 March|2 March|3 March"
gdoc.py delete-row DOC --table 1 --row "Support load" --expect "Lee"
gdoc.py delete-col DOC --table 1 --col "Status" --expect "Open"
gdoc.py add-table DOC --section "Scope" --rows "Method|Days" --rows "Card|3"
```

`add-row` puts the row below `--row` (default: last). A version number at or
below one in the table is refused (`--allow-version-regression`). So is a value
that has no column or row. A bar inside a cell is written `\|`.
`insert-row` and `insert-table` are the old names of `add-row` and `add-table`.

## Many changes at once

### apply

<!-- file: ops.json -->
```json
[{"op": "replace", "find": "two week pilot", "with": "three week pilot"},
 {"op": "set-cell", "table": 1, "row": "Payments", "col": "Status", "with": "Done"}]
```

```bash
gdoc.py apply DOC ops.json
```

`-` reads the list from standard input. Field names are the flag names. All
operations are written together, or none. Output: one line per edit.

## Files: pull, diff, push

```bash
gdoc.py pull DOC -o doc.md
gdoc.py diff doc.md
gdoc.py push doc.md
```

`pull` prints `OK doc.md (27 blocks, 1.4 kB)`. `diff` lists what `push` would
send, or `No changes to push.` Keep the lines `<!-- ... -->` and `{{...}}`: they
mark tabs, images and chips. `push` keeps other people's edits. A passage
changed on both sides is not written: the file gets both versions in a comment,
exit 4. Edit, remove the comment, push again. `--ours` forces your version.
Deleting over 20% of the blocks, or an image or chip, needs `--allow-delete`.
Table columns: use `add-col` and `delete-col`, not the file.

## Comments

Needs `auth --with-comments`.

```bash
gdoc.py comments DOC
gdoc.py comments reply DOC 1 --text "Finance agreed."
gdoc.py comments resolve DOC 1
```

Output: `1. Dina on "5 March" at [Spec / Timeline, paragraph 1]`, the message and
replies. A number stays the same after others are resolved. `--all` adds
resolved ones. `reply ... --resolve` does both.

## Undo

```bash
gdoc.py replace DOC --find "two week pilot" --with "three week pilot"
gdoc.py undo DOC
```

Takes back the last write made from this machine. Refused (exit 4) when that
place was edited since.

## Set up and check

```bash
gdoc.py auth --with-comments
gdoc.py doctor DOC
gdoc.py alias spec "https://docs.google.com/document/d/abc123/edit"
gdoc.py alias
gdoc.py alias --remove spec
gdoc.py demo
```

`auth` flags: `--client FILE` (old: `--credentials`), `--no-browser`,
`--wait SECONDS`, `--account`, `--token`. `doctor` prints one line per check and
the next step for the first failure. `gdoc.py --version` prints the version.
