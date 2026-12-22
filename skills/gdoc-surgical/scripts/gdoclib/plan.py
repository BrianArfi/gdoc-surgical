# python-ok: public skill, runs on strangers' machines with no build step; plugin directories reject binaries
"""Operations planned against one snapshot into one atomic batch.

An operation is a dict with the names of the command line flags. `build` turns a
list of them into a Batch. Nothing here talks to the network.
"""
import difflib
import re
import unicodedata

from . import AMBIGUOUS, ERROR, NOT_FOUND, Change, GdocError, did_you_mean, md, model, short, u16
from .blocks import (TEXT_FIELDS, delete_blocks, fill_cell, insert_blocks, new_column_text_index,
                     new_row_text_index, para_spec, paragraph_style, restore_paragraph,
                     text_style)
from .model import OBJ, Para, Table


class Batch(object):
    def __init__(self):
        self.styles = []     # requests that move no index, run first
        self.edits = []      # (segment key, start, end, order, requests)
        self.lines = []      # what changes, for the output
        self.notes = []
        self.seen = {}       # what numbers pointed at, to check again on a re-plan

    def add(self, seg, start, end, requests):
        self.edits.append((seg.key, start, end, len(self.edits), requests))

    def check_overlaps(self):
        by_segment = {}
        for key, start, end, _, _ in self.edits:
            by_segment.setdefault(key, []).append((start, end))
        for ranges in by_segment.values():
            covered = None
            for start, end in sorted(ranges):
                # sorted: an insertion at the start of a deleted range comes first
                if covered is not None and start < covered:
                    raise GdocError('Two operations touch the same place. Split them into '
                                    'two runs.', AMBIGUOUS)
                if end > start:
                    covered = end

    def requests(self):
        """Later places are written first, so earlier indexes stay true."""
        self.check_overlaps()
        order = sorted(self.edits, key=lambda e: (-e[1], 0 if e[2] > e[1] else 1, -e[3]))
        return self.styles + [r for e in order for r in e[4]]


# -- versions -----------------------------------------------------------------

VERSION_RE = re.compile(r'^v?(\d+)\.(\d+)$', re.I)


def parse_version(text):
    m = VERSION_RE.match((text or '').strip())
    return (int(m.group(1)), int(m.group(2))) if m else None


def check_new_version(new_version, existing_rows):
    """GdocError unless new_version is above every version in the first column."""
    new = parse_version(new_version)
    existing = [(parse_version(r[0]), r[0].strip()) for r in existing_rows if r]
    existing = [e for e in existing if e[0]]
    if not new or not existing:
        return
    highest, raw = max(existing, key=lambda pair: pair[0])
    if new > highest:
        return
    detail = ('v%d.%d already appears in this document' % new
              if any(v == new for v, _ in existing)
              else 'v%d.%d is below %s, the highest version' % (new[0], new[1], raw))
    raise GdocError('version regression refused: %s. Next is at least v%d.%d. Read the table '
                    'again, or add --allow-version-regression.'
                    % (detail, highest[0], highest[1] + 1), ERROR)


# -- words and hunks ----------------------------------------------------------

def _extends(cluster, ch):
    o = ord(ch)
    if cluster.endswith('\n') or ch == '\n':
        return False
    if (o == 0x200d or 0xfe00 <= o <= 0xfe0f or 0x1f3fb <= o <= 0x1f3ff
            or 0xe0020 <= o <= 0xe007f or 0xe0100 <= o <= 0xe01ef
            or unicodedata.category(ch)[0] == 'M'):
        return True
    if cluster[-1] == '\u200d':
        return True
    return (0x1f1e6 <= o <= 0x1f1ff and len(cluster) == 1
            and 0x1f1e6 <= ord(cluster) <= 0x1f1ff)


def clusters(text):
    """Characters as a reader sees them: an emoji or accented letter is one."""
    out = []
    for ch in text:
        if out and _extends(out[-1], ch):
            out[-1] += ch
        else:
            out.append(ch)
    return out


def tokens(text):
    out, word = [], False
    for c in clusters(text):
        is_word = c[0].isalnum() or c[0] == '_'
        if is_word and word:
            out[-1] += c
        else:
            out.append(c)
        word = is_word
    return out


def hunks(old, new, loose=False):
    """[(start, end, replacement)] in offsets of `old`, only the words that differ."""
    a, b = tokens(old), tokens(new)
    key = model.loose if loose else (lambda t: t)
    at = [0]
    for t in a:
        at.append(at[-1] + len(t))
    sm = difflib.SequenceMatcher(None, [key(t) for t in a], [key(t) for t in b],
                                 autojunk=False)
    return [(at[i1], at[i2], ''.join(b[j1:j2]))
            for tag, i1, i2, j1, j2 in sm.get_opcodes() if tag != 'equal']


def _style_at(flow, offset):
    para, off, _ = flow.para_at(offset)
    return para.style_at(off)


def _suggested(flow, start, end):
    for o in range(start, max(end, start + 1)):
        para, off, _ = flow.para_at(o)
        if any(a <= off < b and s for a, b, _, s in para.runs):
            return True
    return False


def edit_flow(batch, flow, start, end, new, loose=False):
    """Turn flow.text[start:end] into `new`, touching only the words that differ."""
    text, seg = flow.text, flow.seg
    bounds = {0, len(text)}
    n = 0
    for c in clusters(text):
        n += len(c)
        bounds.add(n)
    if start not in bounds or end not in bounds:
        raise GdocError('The match starts or ends inside a character. Include the whole '
                        'word in --find.', NOT_FOUND)
    new = new.replace('\r\n', '\n').replace(OBJ, '')
    for a, b, repl in hunks(text[start:end], new, loose):
        _hunk(batch, seg, flow, start + a, start + b, repl)


def _hunk(batch, seg, flow, s, e, repl):
    old = flow.text[s:e]
    if OBJ in old:
        raise GdocError('This edit would remove an image, chip or footnote. Change the words '
                        'around it instead.', NOT_FOUND)
    if _suggested(flow, s, e):
        raise GdocError('This text has a pending suggestion. Accept or reject it in the '
                        'document first.', NOT_FOUND)
    if e > len(flow.text) - 1:
        raise GdocError('The last line break here cannot be removed.', NOT_FOUND)
    a, b, length = flow.index(s), flow.index(e), u16(repl)
    insert = [{'insertText': {'location': seg.location(a), 'text': repl}}]
    if s == e:
        link = s and _style_at(flow, s - 1).get('link')
        if link and _style_at(flow, s).get('link') != link:
            insert.append(text_style(seg, a, a + length, {}, 'link'))
        batch.add(seg, a, a, insert)
        return
    requests = []
    if not repl:
        requests.append({'deleteContentRange': {'range': seg.range(a, b)}})
    elif old[0] == '\n':
        requests.append({'deleteContentRange': {'range': seg.range(a, b)}})
        requests.extend(insert)
    else:
        first = clusters(old)[0]
        m = flow.index(s + len(first))
        requests.append({'insertText': {'location': seg.location(m), 'text': repl}})
        if b > m:
            requests.append({'deleteContentRange': {'range': seg.range(m + length, b + length)}})
        requests.append({'deleteContentRange': {'range': seg.range(a, m)}})
        links = [_style_at(flow, o).get('link') for o in range(s, e)]
        if links[0] and all(x == links[0] for x in links):
            requests.append(text_style(seg, a, a + length, {'link': links[0]}))
    if '\n' in old:
        head, _, _ = flow.para_at(s)
        last, _, _ = flow.para_at(e)
        at = a + u16(repl.split('\n')[0]) if '\n' in repl else a
        requests.extend(restore_paragraph(seg, at, head, last))
    batch.add(seg, a, b, requests)


# -- picking places -----------------------------------------------------------

class Context(object):
    def __init__(self, doc, batch, tab):
        self.doc, self.batch, self.default_tab = doc, batch, tab
        self.n = 0

    def tab(self, op):
        return self.doc.tab(op.get('tab')) or self.default_tab

    def same(self, name, value):
        """Remember what a number pointed at."""
        self.batch.seen[(self.n, name)] = value


def need(op, *names):
    for name in names:
        if op.get(name) is None:
            raise GdocError('%s needs --%s' % (op.get('op'), name.replace('_', '-')), NOT_FOUND)


def expected(op, text, what):
    """--expect names text that must be in the target."""
    expect = op.get('expect')
    if expect is not None and model.fold(str(expect)) not in model.fold(text):
        raise GdocError('The %s does not contain --expect "%s". It is: "%s". Nothing changed.'
                        % (what, short(str(expect), 60), short(text, 120)), NOT_FOUND)


# Marks that only markdown gives a meaning. In a plain text field readers would see them.
_MARKS = re.compile(r'(?<![\w*\\])\*\*(?=\S)(?P<bold>[^\n]+?)(?<=\S)\*\*(?![\w*])'
                    r'|(?<![\w~])~~(?=\S)(?P<strike>[^~\n]+)~~(?![\w~])'
                    r'|\[(?P<words>[^\[\]\n]+)\]\((?P<url>(?:https?://|mailto:)[^()\s]+)\)')


def plain(op, text, old=''):
    """The text of a field that is written as it stands, or an error when it holds markdown."""
    m = None if op.get('literal') or _MARKS.search(old) else _MARKS.search(text)
    if not m:
        return text
    if op['op'] == 'insert':
        todo = 'Use --md instead of --text.'
    else:
        words = m.group('bold') or m.group('strike') or m.group('words')
        todo = 'Write "%s", then run: gdoc.py %s DOC --find "%s" %s.' % (
            short(words, 40), 'link' if m.group('url') else 'style', short(words, 40),
            '--url "%s"' % m.group('url') if m.group('url') else '--bold' if m.group('bold') else '--strike')
    raise GdocError('"%s" is markdown, and this field is plain text: readers would see the marks. %s '
                    'To write the marks on purpose add --literal. Nothing changed.'
                    % (short(m.group(0), 60), todo), NOT_FOUND)


def matches(ctx, op, needle, one=False):
    """The matches the operation is about."""
    hits = _matches(ctx, op, needle, one)
    if op.get('op') != 'delete':                # delete checks the whole block itself
        for m in hits:
            expected(op, m.para.shown(), 'paragraph with "%s"' % short(needle, 40))
    return hits


def _matches(ctx, op, needle, one):
    doc, tab = ctx.doc, ctx.tab(op)
    hits = model.find(doc, needle, tab, op.get('section'), bool(op.get('match_case')))
    if not hits:
        near = model.closest(doc, needle, tab, 3)
        hint = '\nClosest: %s' % ' | '.join(
            '[%s] "%s"' % (model.place(doc, p), short(text, 60)) for p, text in near) if near else ''
        raise GdocError('Nothing matches "%s".%s' % (short(needle, 40), hint), NOT_FOUND)
    if op.get('nth') is not None:
        n = int(op['nth'])
        if not 1 <= n <= len(hits):
            raise GdocError('--nth %d is out of range, %d matches.' % (n, len(hits)), NOT_FOUND)
        ctx.same('matches of "%s"' % short(needle, 30), len(hits))
        return [hits[n - 1]]
    if len(hits) > 1 and (one or not op.get('all')):
        listed = '; '.join('%d. [%s] %s' % (i + 1, model.place(doc, m.para),
                                            short(m.context(20), 60))
                           for i, m in enumerate(hits[:5]))
        more = ' and %d more' % (len(hits) - 5) if len(hits) > 5 else ''
        raise GdocError('"%s" matches %d places: %s%s.\nPick one with --nth N or --section X%s.'
                        % (short(needle, 40), len(hits), listed, more,
                           '' if one else ', or --all'), AMBIGUOUS)
    return hits


def pick_table(ctx, op):
    value = op.get('table')
    table = model.find_table(ctx.doc, value, ctx.tab(op))
    if value is None or str(value).strip().isdigit():
        ctx.same('table %d' % table.number, table.header)
    return table


def pick_row(ctx, table, value):
    r = model.find_row(table, value)
    if str(value).strip().lstrip('-').isdigit():
        ctx.same('table %s row %s' % (table.number, value), table.rows[r].cells[0].text)
    return r


def pick_col(ctx, table, value):
    c = model.find_col(table, value)
    if str(value).strip().lstrip('-').isdigit():
        ctx.same('table %s column %s' % (table.number, value),
                 table.header[c] if c < len(table.header) else '')
    return c


def split_values(op, name='cells', value=None):
    """Cell values from "A|B|C" (a bar in a cell is \\|) or a list."""
    value = op[name] if value is None else value
    if isinstance(value, str):
        value = [v.replace('\\|', '|') for v in re.split(r'(?<!\\)\|', value)]
    return [plain(op, str(v).strip()) for v in value]


def _fits(values, room, what, names):
    """A value too many would be lost, so nothing is written."""
    if len(values) > room:
        raise GdocError('%d values for %d %s (%s). The value "%s" has no place. Nothing changed. '
                        'A bar inside a cell is written \\|.' % (
                            len(values), room, what, short(' | '.join(names), 60), short(values[room], 40)), NOT_FOUND)


def _name(table):
    return 'table %d' % table.number


def _rows_text(table):
    return [r.texts for r in table.rows]


def _unmerged(table):
    if table.merged():
        raise GdocError('Table %d has merged cells. Change rows and columns in the browser.'
                        % table.number, NOT_FOUND)


# -- operations ---------------------------------------------------------------

def op_replace(ctx, op):
    need(op, 'find', 'with')
    find, new = str(op['find']), plain(op, str(op['with']), str(op['find']))
    for m in matches(ctx, op, find):
        old = m.text
        loose = len(old) == len(find) and any(x.lower() != y.lower() for x, y in zip(old, find))
        edit_flow(ctx.batch, m.flow, m.start, m.end, new, loose)
        ctx.batch.lines.append(Change(model.place(ctx.doc, m.para) + ': ', short(old, 50), short(new, 50)))


def op_link(ctx, op):
    need(op, 'find', 'url')
    for m in matches(ctx, op, str(op['find'])):
        flow, seg = m.flow, m.flow.seg
        ctx.batch.styles.append(text_style(seg, flow.index(m.start), flow.index(m.end),
                                           {'link': md.link_value(str(op['url']))}))
        ctx.batch.lines.append('%s: linked "%s"' % (model.place(ctx.doc, m.para),
                                                   short(m.text, 50)))


COLORS = {'black': '000000', 'white': 'ffffff', 'red': 'cc0000', 'green': '38761d',
          'blue': '1155cc', 'yellow': 'ffff00', 'orange': 'e69138', 'purple': '674ea7',
          'gray': '666666'}


def color(value):
    text = COLORS.get(str(value).lower(), str(value).lstrip('#'))
    if not re.match(r'^[0-9a-fA-F]{6}$', text):
        raise GdocError('Unknown color "%s". Use #rrggbb or: %s'
                        % (value, ', '.join(sorted(COLORS))), NOT_FOUND)
    return {'color': {'rgbColor': dict(
        (k, int(text[i:i + 2], 16) / 255.0) for k, i in (('red', 0), ('green', 2), ('blue', 4)))}}


def op_style(ctx, op):
    need(op, 'find')
    style, fields, shown = {}, [], []
    for name, field in (('bold', 'bold'), ('italic', 'italic'), ('underline', 'underline'),
                        ('strike', 'strikethrough')):
        if op.get(name):
            style[field] = True
            fields.append(field)
            shown.append(name)
    if op.get('code'):
        style['weightedFontFamily'] = {'fontFamily': md.MONO}
        fields.append('weightedFontFamily')
        shown.append('code')
    for name, field in (('color', 'foregroundColor'), ('highlight', 'backgroundColor')):
        if op.get(name):
            style[field] = color(op[name])
            fields.append(field)
            shown.append('%s %s' % (name, op[name]))
    off = op.get('off') or []
    names = {'strike': 'strikethrough', 'code': 'weightedFontFamily',
             'color': 'foregroundColor', 'highlight': 'backgroundColor'}
    for name in ([off] if isinstance(off, str) else off):
        field = names.get(name, name)
        if field not in TEXT_FIELDS.split(','):
            raise GdocError('Unknown style "%s" for --off.' % name, NOT_FOUND)
        fields.append(field)
        style.pop(field, None)
        shown.append('no ' + name)
    heading = op.get('heading')
    if heading is not None:
        heading = int(heading)
        if not 0 <= heading <= 6:
            raise GdocError('--heading is 0 (normal text) to 6.', NOT_FOUND)
        shown.append('heading %d' % heading if heading else 'normal text')
    if op.get('clear'):
        shown.append('cleared')
    if not shown:
        raise GdocError('style needs --bold, --italic, --code, --color, --highlight, '
                        '--heading, --off or --clear', NOT_FOUND)
    for m in matches(ctx, op, str(op['find'])):
        flow, seg = m.flow, m.flow.seg
        a, b = flow.index(m.start), flow.index(m.end)
        if op.get('clear'):
            ctx.batch.styles.append(text_style(seg, a, b, {}, TEXT_FIELDS))
        if fields:
            ctx.batch.styles.append(text_style(seg, a, b, style, ','.join(sorted(set(fields)))))
        if heading is not None:
            named = 'HEADING_%d' % heading if heading else 'NORMAL_TEXT'
            ctx.batch.styles.append(paragraph_style(seg, a, b, {'namedStyleType': named}))
        ctx.batch.lines.append('%s: "%s" %s' % (model.place(ctx.doc, m.para),
                                               short(m.text, 40), ', '.join(shown)))


def op_set_cell(ctx, op):
    need(op, 'row', 'with')
    table = pick_table(ctx, op)
    r = pick_row(ctx, table, op['row'])
    c = pick_col(ctx, table, 0 if op.get('col') is None else op['col'])
    if c >= len(table.rows[r].cells):
        raise GdocError('Row %d has no column %d.' % (r, c), NOT_FOUND)
    cell = table.rows[r].cells[c]
    new = plain(op, str(op['with']), cell.text)
    if c == 0 and not op.get('allow_version_regression'):
        check_new_version(new, _rows_text(table))
    expect = op.get('expect')
    if expect is not None and model.fold(str(expect)) not in model.fold(cell.text):
        raise GdocError('Cell (%d, %d) of %s does not contain --expect "%s". It is: "%s". '
                        'Nothing changed.' % (r, c, _name(table), short(str(expect), 60),
                                              short(cell.text, 120)), NOT_FOUND)
    if len(cell.paras) != len(cell.blocks) or not cell.paras:
        raise GdocError('This cell holds a table. Change text in it with replace --find, '
                        'or edit the cell in the browser.', NOT_FOUND)
    flow = model.Flow(table.seg, cell.paras)
    edit_flow(ctx.batch, flow, 0, len(flow.text) - 1, new)
    ctx.batch.lines.append(Change(
        model.place(ctx.doc, cell.paras[0]) + ': ', short(cell.text, 50), short(new, 50)))


def op_add_row(ctx, op):
    need(op, 'cells')
    table = pick_table(ctx, op)
    _unmerged(table)
    # no --row: "the last row", also after a re-plan
    r = len(table.rows) - 1 if op.get('row') is None else pick_row(ctx, table, op['row'])
    values = split_values(op)
    _fits(values, table.columns, 'columns', table.header)
    expected(op, ' | '.join(table.rows[r].texts), 'row above the new one')
    if values and not op.get('allow_version_regression'):
        check_new_version(values[0], _rows_text(table))
    seg, at = table.seg, table.rows[r].end
    requests = [{'insertTableRow': {'tableCellLocation': {
        'tableStartLocation': seg.location(table.start), 'rowIndex': r, 'columnIndex': 0},
        'insertBelow': True}}]
    for c in range(len(values) - 1, -1, -1):
        requests.extend(fill_cell(seg, new_row_text_index(at, c), [para_spec(values[c])]))
    ctx.batch.add(seg, at, at, requests)
    ctx.batch.lines.append('%s: row added after row %d: %s' % (
        _name(table), r, short(' | '.join(values), 80)))


def op_delete_row(ctx, op):
    need(op, 'row', 'expect')
    table = pick_table(ctx, op)
    _unmerged(table)
    r = pick_row(ctx, table, op['row'])
    row = table.rows[r]
    text = ' | '.join(row.texts)
    if model.fold(str(op['expect'])) not in model.fold(text):
        raise GdocError('Row %d of %s does not contain --expect "%s". It is: "%s". Nothing '
                        'deleted.' % (r, _name(table), short(str(op['expect']), 60),
                                      short(text, 120)), NOT_FOUND)
    if len(table.rows) == 1:
        raise GdocError('This is the only row. Delete the table in the browser.', NOT_FOUND)
    seg = table.seg
    ctx.batch.add(seg, row.start, row.end, [{'deleteTableRow': {'tableCellLocation': {
        'tableStartLocation': seg.location(table.start), 'rowIndex': r, 'columnIndex': 0}}}])
    ctx.batch.lines.append('%s: row %d deleted: %s' % (_name(table), r, short(text, 80)))


def op_add_col(ctx, op):
    need(op, 'cells')
    table = pick_table(ctx, op)
    _unmerged(table)
    c = table.columns - 1 if op.get('col') is None else pick_col(ctx, table, op['col'])
    values = split_values(op)
    _fits(values, len(table.rows), 'rows', [r.texts[0] if r.texts else '' for r in table.rows])
    seg = table.seg
    requests = [{'insertTableColumn': {'tableCellLocation': {
        'tableStartLocation': seg.location(table.start), 'rowIndex': 0, 'columnIndex': c},
        'insertRight': True}}]
    for r in range(len(values) - 1, -1, -1):
        requests.extend(fill_cell(seg, new_column_text_index(table.rows[r].cells[c].end, r),
                                  [para_spec(values[r])]))
    ctx.batch.add(seg, table.start, table.end, requests)
    ctx.batch.lines.append('%s: column added after column %d: %s' % (
        _name(table), c, short(' | '.join(values), 80)))


def op_delete_col(ctx, op):
    need(op, 'col', 'expect')
    table = pick_table(ctx, op)
    _unmerged(table)
    c = pick_col(ctx, table, op['col'])
    text = ' | '.join(r.cells[c].text for r in table.rows)
    if model.fold(str(op['expect'])) not in model.fold(text):
        raise GdocError('Column %d of %s does not contain --expect "%s". It is: "%s". Nothing '
                        'deleted.' % (c, _name(table), short(str(op['expect']), 60),
                                      short(text, 120)), NOT_FOUND)
    if table.columns == 1:
        raise GdocError('This is the only column. Delete the table in the browser.', NOT_FOUND)
    seg = table.seg
    ctx.batch.add(seg, table.start, table.end, [{'deleteTableColumn': {'tableCellLocation': {
        'tableStartLocation': seg.location(table.start), 'rowIndex': 0, 'columnIndex': c}}}])
    ctx.batch.lines.append('%s: column %d deleted: %s' % (_name(table), c, short(text, 80)))


def gap(ctx, op):
    """(segment, block list, position, words for the output) of an insert."""
    doc = ctx.doc
    if op.get('after') is not None and op.get('before') is not None:
        raise GdocError('--after and --before are two places. Keep one.', NOT_FOUND)
    anchor = op.get('after') if op.get('after') is not None else op.get('before')
    if anchor is not None:
        after = op.get('after') is not None
        para = matches(ctx, op, str(anchor), one=True)[0].para
        if para.cell:
            table, r, c = para.cell
            blocks = table.rows[r].cells[c].blocks
        else:
            blocks = para.seg.blocks
        k = next(i for i, b in enumerate(blocks) if b is para)
        return (para.seg, blocks, k + 1 if after else k, '%s "%s"' % (
            'after' if after else 'before', short(str(anchor), 40)))
    if op.get('section'):
        head = model.find_section(doc, op['section'], ctx.tab(op))
        end = model.section_end(head.seg, head)
        expected(op, _all_text(head.seg.blocks[head.top:end]), 'section')
        return (head.seg, head.seg.blocks, head.top + 1 if op.get('start') else end,
                'at the %s of section "%s"' % ('start' if op.get('start') else 'end', short(head.shown(), 40)))
    seg = (ctx.tab(op) or doc.tabs[0]).body
    if op.get('start'):
        return seg, seg.blocks, 0, 'at the start'
    return seg, seg.blocks, len(seg.blocks), 'at the end'


def markdown_specs(source):
    """Block specs from markdown."""
    source = str(source)
    if '\n' not in source:
        source = source.replace('\\n', '\n')
    out = []

    def styles(runs):
        result = []
        for a, b, attrs in runs:
            style = md.style_for(attrs)[0]
            if style:
                result.append((a, b, style))
        return result

    def no_objects(objs):
        if objs:
            raise GdocError('Markdown cannot create "{%s}". Images: use the image command.'
                            % sorted(objs.values())[0], NOT_FOUND)

    for block in md.parse(source):
        if block['kind'] == 'p':
            no_objects(block['objs'])
            out.append(para_spec(block['text'], styles(block['runs']),
                                 {'namedStyleType': block['named']}, block['list']))
        elif block['kind'] == 'table':
            rows = []
            for row in block['rows']:
                cells = []
                for text, runs, objs in row:
                    no_objects(objs)
                    cells.append(_split_paragraphs(text, styles(runs)))
                rows.append(cells)
            out.append({'kind': 't', 'rows': rows})
        elif block['kind'] == 'keep':
            raise GdocError('"keep" lines belong to push, not insert.', NOT_FOUND)
    return out


def _split_paragraphs(text, styles):
    out, at = [], 0
    for line in text.split('\n'):
        end = at + len(line)
        out.append(para_spec(line, [(max(a, at) - at, min(b, end) - at, s)
                                    for a, b, s in styles if a < end and b > at]))
        at = end + 1
    return out


_HEADING = re.compile(r'^(#{1,4})\s+(.*)$')
_BULLET = re.compile(r'^[-*]\s+(.*)$')


def plain_specs(text):
    """The simple format of the 1.0 `append --text`: headings, bullets, plain lines."""
    out = []
    for line in str(text).replace('\\n', '\n').split('\n'):
        line = line.replace(OBJ, '')
        heading, bullet = _HEADING.match(line), _BULLET.match(line)
        if heading:
            out.append(para_spec(heading.group(2), pstyle={
                'namedStyleType': 'HEADING_%d' % len(heading.group(1))}))
        elif bullet:
            out.append(para_spec(bullet.group(1), lst=('bullet', 0)))
        else:
            out.append(para_spec(line))
    return out


def op_insert(ctx, op):
    if op.get('md') is None and op.get('text') is None:
        raise GdocError('insert needs --md "markdown" or --text "lines"', NOT_FOUND)
    if op.get('md') is not None and op.get('text') is not None:
        raise GdocError('Give --md or --text, not both.', NOT_FOUND)
    specs = markdown_specs(op['md']) if op.get('md') is not None else plain_specs(plain(op, str(op['text'])))
    ctx.batch.notes += md.unshown(op['md']) if op.get('md') is not None else []
    seg, blocks, k, where = gap(ctx, op)
    if any(s['kind'] == 't' for s in specs) and (seg.kind == 'footnote'
                                                 or blocks is not seg.blocks):
        raise GdocError('A table cannot be inserted inside a cell or a footnote.', NOT_FOUND)
    insert_blocks(ctx.batch, seg, blocks, k, specs)
    first = next((s['text'] for s in specs if s['kind'] == 'p'), 'table')
    ctx.batch.lines.append('%d block(s) inserted %s: "%s"' % (len(specs), where, short(first, 50)))


def op_add_table(ctx, op):
    if op.get('rows'):
        rows = op['rows'] if isinstance(op['rows'], list) else [op['rows']]
        rows = [split_values(op, value=r) for r in rows]
        width = max(len(r) for r in rows)
        rows = [[[para_spec(v)] for v in r + [''] * (width - len(r))] for r in rows]
        specs = [{'kind': 't', 'rows': rows}]
    else:
        need(op, 'md')
        specs = markdown_specs(op['md'])
        if len(specs) != 1 or specs[0]['kind'] != 't':
            raise GdocError('add-table --md takes exactly one table.', NOT_FOUND)
    seg, blocks, k, where = gap(ctx, op)
    if seg.kind == 'footnote' or blocks is not seg.blocks:
        raise GdocError('A table cannot be inserted inside a cell or a footnote.', NOT_FOUND)
    insert_blocks(ctx.batch, seg, blocks, k, specs)
    rows = specs[0]['rows']
    ctx.batch.lines.append('%dx%d table added %s' % (len(rows), len(rows[0]), where))


def op_image(ctx, op):
    need(op, 'url')
    seg, blocks, k, where = gap(ctx, op)
    insert_blocks(ctx.batch, seg, blocks, k,
                  [para_spec(image=(str(op['url']), op.get('width')))])
    ctx.batch.lines.append('image inserted %s' % where)


def _all_text(blocks):
    out = []
    for b in blocks:
        if isinstance(b, Para):
            out.append(b.body_text)
        elif isinstance(b, Table):
            for row in b.rows:
                out.append(' | '.join(row.texts))
    return '\n'.join(out)


def op_delete(ctx, op):
    need(op, 'expect')
    if op.get('paragraph') is not None:
        para = matches(ctx, dict(op, paragraph=None), str(op['paragraph']), one=True)[0].para
        seg = para.seg
        if para.cell:
            table, r, c = para.cell
            blocks = table.rows[r].cells[c].blocks
        else:
            blocks = seg.blocks
        a = b = next(i for i, x in enumerate(blocks) if x is para)
        what = 'paragraph'
    elif op.get('section'):
        head = model.find_section(ctx.doc, op['section'], ctx.tab(op))
        seg, blocks = head.seg, head.seg.blocks
        a, b = head.top, model.section_end(seg, head) - 1
        what = 'section "%s"' % short(head.shown(), 40)
    else:
        raise GdocError('delete needs --section X or --paragraph "text"', NOT_FOUND)
    text = _all_text(blocks[a:b + 1])
    if model.fold(str(op['expect'])) not in model.fold(text):
        raise GdocError('The %s does not contain --expect "%s". It is: "%s". Nothing deleted.'
                        % (what, short(str(op['expect']), 60), short(text, 120)), NOT_FOUND)
    note = delete_blocks(ctx.batch, seg, blocks, a, b)
    ctx.batch.lines.append('%s deleted (%d block(s)): "%s"%s'
                           % (what, b - a + 1, short(text, 100), note and '; ' + note))


OPS = {
    'replace': op_replace, 'link': op_link, 'style': op_style, 'set-cell': op_set_cell,
    'add-row': op_add_row, 'delete-row': op_delete_row, 'add-col': op_add_col,
    'delete-col': op_delete_col, 'add-table': op_add_table, 'insert': op_insert,
    'delete': op_delete, 'image': op_image,
}
# What each operation reads. A field that is not here would do nothing, so it is refused.
STYLES = ('bold', 'italic', 'underline', 'strike', 'code', 'color', 'highlight', 'off', 'heading', 'clear')
_PICK = ('section', 'match_case', 'nth', 'all', 'expect')
_PLACE = ('after', 'before', 'section', 'start', 'end', 'nth', 'match_case', 'expect')
TAKES = {
    'replace': ('find', 'with', 'literal') + _PICK, 'link': ('find', 'url') + _PICK,
    'style': ('find',) + STYLES + _PICK,
    'set-cell': ('table', 'row', 'col', 'with', 'expect', 'allow_version_regression', 'literal'),
    'add-row': ('table', 'row', 'cells', 'expect', 'allow_version_regression', 'literal'),
    'delete-row': ('table', 'row', 'expect'), 'add-col': ('table', 'col', 'cells', 'literal'),
    'delete-col': ('table', 'col', 'expect'), 'add-table': ('rows', 'md', 'literal') + _PLACE,
    'insert': ('md', 'text', 'literal') + _PLACE, 'image': ('url', 'width') + _PLACE,
    'delete': ('paragraph', 'section', 'expect', 'nth', 'match_case'),
}
# Names of version 1.
ALIASES = {'linkify': ('link', {'all': True}), 'insert-row': ('add-row', {}),
           'insert-table': ('add-table', {}), 'append': ('insert', {'end': True})}


def normalise(op):
    if not isinstance(op, dict) or not op.get('op'):
        raise GdocError('Every operation needs "op". One of: %s' % ', '.join(sorted(OPS)),
                        NOT_FOUND)
    op = dict((k.replace('-', '_'), v) for k, v in op.items())
    name, extra = ALIASES.get(op['op'], (op['op'], {}))
    if name not in OPS:
        raise GdocError('Unknown operation "%s". One of: %s' % (op['op'], ', '.join(sorted(OPS))),
                        NOT_FOUND)
    op.update(extra)
    op['op'] = name
    for key, value in sorted(op.items()):
        if key not in TAKES[name] + ('op', 'tab') and value is not None and value is not False:
            flag = key.replace('_', '-')
            hint = ' Format after it: gdoc.py style DOC --find "text" --%s.' % flag if key in STYLES else \
                did_you_mean(key, TAKES[name])
            raise GdocError('%s does not take --%s.%s It takes: %s. Nothing changed.' % (
                name, flag, hint, ', '.join('--' + k.replace('_', '-') for k in TAKES[name] + ('tab',))), NOT_FOUND)
    return op


def build(doc, ops, tab=None):
    """One Batch for all operations, planned against the same snapshot."""
    batch = Batch()
    ctx = Context(doc, batch, tab)
    for n, op in enumerate(ops):
        ctx.n = n
        op = normalise(op)
        OPS[op['op']](ctx, op)
    batch.check_overlaps()
    return batch
