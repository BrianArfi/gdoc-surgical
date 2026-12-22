# python-ok: public skill, runs on strangers' machines with no build step; plugin directories reject binaries
"""pull, diff and push: edit a local markdown file, send only what changed.

A push is a three-way merge of the base (what pull wrote), my file and the live
document: on blocks, then on the rows and cells of a table. Every change is
applied to an emulated copy of the live document, so the indexes of the next
one are true, and all requests go out as one write.
"""
import copy
import difflib
import hashlib
import json
import os
import re
import sys
import time

from . import (CONFLICT, NOT_FOUND, OK, Change, GdocError, Parser, blocks, commands, differ, emulator,
               journal, md, model, plan, short, u16)

NAMES = ('pull', 'diff', 'push')
_HEADER = re.compile(r'^<!--\s*gdoc:\s*(\S+)\s+base\s+([0-9a-f]+)\s*-->\s*$')
_SEGMENT = re.compile(r'^<!--\s*segment:\s*(\S+?)\s*-->[ \t]*$', re.M)
_CONFLICT = '<!-- conflict:'
_NUMBERED = re.compile(r'\b(image|footnote|nested table) (?:\d+|\?)')
CAP = 20


# -- units: one block of a file, the base or the live document ----------------

def _label(text):
    return _NUMBERED.sub(r'\1', text)


def _merged_runs(runs):
    out = []
    for a, b, attrs in runs:
        if out and out[-1][1] == a and out[-1][2] == attrs:
            out[-1][1] = b
        else:
            out.append([a, b, attrs])
    return out


def _cell_sig(cell):
    text, runs, objs = cell
    return json.dumps([text, _merged_runs(runs),
                       [[i, _label(objs[i])] for i in sorted(objs)]], sort_keys=True)


def _row_sig(row):
    return json.dumps([_cell_sig(c) for c in row])


class Unit(object):
    def __init__(self, line, block, k=None):
        self.line, self.block, self.k = line, block, k  # k: index in seg.blocks
        self.kind = block['kind']
        if self.kind == 'p':
            self.sig = 'p' + json.dumps([block['named'], block['list'], _cell_sig(
                (block['text'], block['runs'], block['objs']))])
            self.text = block['text']
        elif self.kind == 'table':
            self.sig = 't' + json.dumps([_row_sig(r) for r in block['rows']])
            self.text = ' '.join(c[0] for r in block['rows'] for c in r)
        else:
            self.sig = 'k' + _label(block['label'])
            self.text = block['label']


class _Row(object):
    def __init__(self, row, k):
        self.row, self.k, self.kind = row, k, 'row'
        self.sig = _row_sig(row)
        self.text = ' '.join(c[0] for c in row)


def _units(source):
    """(units, comment lines) of a piece of markdown."""
    units, comments = [], []
    for piece in md.split_blocks(source):
        parsed = md.parse_block(piece)
        for b in parsed:
            if b['kind'] == 'comment':
                comments.append(b['text'])
            else:
                line = piece if len(parsed) == 1 else '```\n%s\n```' % b['text']
                units.append(Unit(line, b))
    return units, comments


def _live_units(seg):
    out = []
    positions = dict((id(b), k) for k, b in enumerate(seg.blocks))
    for line, block in md.render_blocks(seg.blocks):
        for unit in _units(line)[0]:
            unit.k = positions[id(block)]
            out.append(unit)
    return out


# -- alignment ----------------------------------------------------------------

def _pair(a, b):
    """Order preserving pairs of two changed stretches, by similarity."""
    def score(i, j):
        x, y = a[i], b[j]
        if x.kind != y.kind or x.kind == 'keep':
            return None
        ratio = difflib.SequenceMatcher(None, x.text, y.text, autojunk=False).ratio()
        if ratio >= 0.35 or (len(a) == len(b) and i == j):
            return ratio + 0.01
        return None

    n, m = len(a), len(b)
    best = [[0.0] * (m + 1) for _ in range(n + 1)]
    pick = [[None] * (m + 1) for _ in range(n + 1)]
    for i in range(n - 1, -1, -1):
        for j in range(m - 1, -1, -1):
            best[i][j], pick[i][j] = best[i + 1][j], 'a'
            if best[i][j + 1] > best[i][j]:
                best[i][j], pick[i][j] = best[i][j + 1], 'b'
            s = score(i, j) if n * m <= 10000 or abs(i - j) < 20 else None
            if s is not None and best[i + 1][j + 1] + s > best[i][j]:
                best[i][j], pick[i][j] = best[i + 1][j + 1] + s, 'ab'
    pairs, i, j = {}, 0, 0
    while i < n and j < m:
        if pick[i][j] == 'ab':
            pairs[i] = j
        i, j = i + ('a' in pick[i][j]), j + ('b' in pick[i][j])
    return pairs


def align(base, other):
    """({base index: other index}, {base index to insert before: [other index]})."""
    pairs, inserts = {}, {}
    ops = difflib.SequenceMatcher(None, [x.sig for x in base], [x.sig for x in other],
                                  autojunk=False).get_opcodes()
    for tag, i1, i2, j1, j2 in ops:
        if tag == 'equal':
            pairs.update((i1 + n, j1 + n) for n in range(i2 - i1))
            continue
        found = _pair(base[i1:i2], other[j1:j2])
        pairs.update((i1 + i, j1 + j) for i, j in found.items())
        used = dict((j1 + j, i1 + i) for i, j in found.items())
        at = i1
        for j in range(j1, j2):
            if j in used:
                at = used[j] + 1
            else:
                inserts.setdefault(at, []).append(j)
    return pairs, inserts


# -- changing one paragraph or cell -------------------------------------------

def _attrs_by_char(length, runs):
    out = [{}] * length
    for a, b, attrs in runs:
        for i in range(a, min(b, length)):
            out[i] = attrs
    return out


def _real_attrs(paras):
    out = []
    for n, p in enumerate(paras):
        if n:
            out.append({})
        out.extend(_attrs_by_char(len(p.body_text), md.para_runs(p)))
    return out


def _edges(real, parsed):
    """Spaces at the edges of the live text that markdown does not keep."""
    if real == parsed:
        return '', ''
    at = real.find(parsed) if parsed else len(real)
    pre, suf = real[:at], real[at + len(parsed):]
    if at < 0 or pre.strip() or suf.strip():
        raise GdocError('"%s" cannot be edited through markdown. Use gdoc.py replace.'
                        % short(real, 40), NOT_FOUND)
    return pre, suf


def change_text(apply, get_paras, base, mine):
    """Turn the paragraphs get_paras(doc) returns from `base` into `mine`.

    base and mine are (text, runs, objs); apply(fn) runs fn(batch, doc) on the
    emulated document.
    """
    found = {}

    def text_edit(batch, doc):
        paras = get_paras(doc)
        flow = model.Flow(paras[0].seg, paras)
        real = flow.text[:-1]
        pre, suf = _edges(real, base[0])
        new = pre + mine[0] + suf
        old_parts, new_parts = real.split(model.OBJ), new.split(model.OBJ)
        if [_label(base[2][i]) for i in sorted(base[2])] != \
                [_label(mine[2][i]) for i in sorted(mine[2])]:
            raise GdocError('"%s": the {{...}} placeholders must all stay, in the same order. '
                            'Images, chips and footnotes cannot be changed from markdown.'
                            % short(mine[0].replace(model.OBJ, '{{..}}'), 40), NOT_FOUND)
        start = len(real)
        for old_part, new_part in reversed(list(zip(old_parts, new_parts))):
            start -= len(old_part)
            if old_part != new_part:
                plan.edit_flow(batch, flow, start, start + len(old_part), new_part)
            start -= 1
        found.update(real=real, new=new, pre=len(pre), attrs=_real_attrs(paras))

    apply(text_edit)

    def style_edit(batch, doc):
        paras = get_paras(doc)
        flow = model.Flow(paras[0].seg, paras)
        real, new, pre = found['real'], found['new'], found['pre']
        base_attrs = _attrs_by_char(len(base[0]), base[1])
        mine_attrs = _attrs_by_char(len(mine[0]), mine[1])
        now = _real_attrs(paras)
        origin = {}
        for a, b, n in difflib.SequenceMatcher(None, real, new,
                                               autojunk=False).get_matching_blocks():
            origin.update((b + i, a + i) for i in range(n))
        runs = []
        for i, ch in enumerate(new):
            m = i - pre
            want = mine_attrs[m] if 0 <= m < len(mine_attrs) else {}
            if i in origin:
                j = origin[i]
                was = base_attrs[j - pre] if 0 <= j - pre < len(base_attrs) else {}
                target = dict(found['attrs'][j])
                for name in md.ATTRS:
                    if want.get(name) != was.get(name):
                        target[name] = want.get(name)
            else:
                target = want
            current = now[i] if i < len(now) else {}
            diff = dict((name, target.get(name)) for name in md.ATTRS
                        if target.get(name) != current.get(name))
            if not diff or ch == '\n':
                continue
            if runs and runs[-1][1] == i and runs[-1][2] == diff:
                runs[-1][1] = i + 1
            else:
                runs.append([i, i + 1, diff])
        for a, b, diff in runs:
            style, fields = md.style_for(diff)
            batch.styles.append(plan.text_style(
                flow.seg, flow.index(a), flow.index(b - 1) + u16(new[b - 1]), style, fields))

    apply(style_edit)


def change_paragraph(apply, key, k, base, mine):
    def get_paras(doc):
        return [_segment(doc, key).blocks[k]]

    b, m = base.block, mine.block
    change_text(apply, get_paras, (b['text'], b['runs'], b['objs']),
                (m['text'], m['runs'], m['objs']))

    def style_edit(batch, doc):
        para = get_paras(doc)[0]
        seg, start = para.seg, para.start
        if m['named'] != b['named']:
            batch.styles.append({'updateParagraphStyle': {
                'range': seg.range(start, para.end),
                'paragraphStyle': {'namedStyleType': m['named']},
                'fields': 'namedStyleType'}})
        if m['list'] != b['list']:
            requests = []
            if para.bullet is not None:
                requests.append({'deleteParagraphBullets': {
                    'range': seg.range(start, para.end)}})
            if m['list']:
                kind, level = m['list']
                if level:
                    requests.append({'insertText': {'location': seg.location(start),
                                                    'text': '\t' * level}})
                requests.append({'createParagraphBullets': {
                    'range': seg.range(start, para.end + level),
                    'bulletPreset': blocks.PRESETS[kind]}})
            batch.add(seg, start, para.end, requests)

    apply(style_edit)


# -- new blocks ----------------------------------------------------------------

def _no_objects(objs):
    if objs:
        raise GdocError('A new line cannot hold {{%s}}. Images, chips and footnotes cannot be '
                        'created, copied or moved from markdown.' % sorted(objs.values())[0],
                        NOT_FOUND)


def _para_specs(text, runs, named='NORMAL_TEXT', lst=None):
    out, offset = [], 0
    for part in text.split('\n'):
        end = offset + len(part)
        styles = [(max(a, offset) - offset, min(b, end) - offset, md.style_for(attrs)[0])
                  for a, b, attrs in runs if a < end and b > offset]
        out.append(blocks.para_spec(part, styles, {'namedStyleType': named},
                                    tuple(lst) if lst else None))
        offset = end + 1
    return out


def _spec(unit):
    b = unit.block
    if unit.kind == 'keep':
        raise GdocError('The placeholder line "%s" cannot be added, copied, moved or edited. '
                        'Put it back where pull wrote it.' % short(unit.line, 60), NOT_FOUND)
    if unit.kind == 'p':
        _no_objects(b['objs'])
        return _para_specs(b['text'], b['runs'], b['named'], b['list'])[0]
    rows = []
    for row in b['rows']:
        for cell in row:
            _no_objects(cell[2])
        rows.append([_para_specs(cell[0], cell[1]) for cell in row])
    return {'kind': 't', 'rows': rows}


# -- the merge ----------------------------------------------------------------

def _segment(doc, key):
    return next(s for s in doc.segments() if s.key == key)


def _quote(unit):
    return '"%s"' % short(unit.line, 50)


def _objects(unit):
    """Does deleting this block remove something markdown cannot put back?"""
    if unit.kind == 'p':
        return bool(unit.block['objs'])
    if unit.kind == 'table':
        return any(c[2] for r in unit.block['rows'] for c in r)
    return True


class Plan(object):
    """What one push does. Has what commands.send wants from a Batch."""

    def __init__(self, doc, parsed, ours):
        self.doc = model.Doc(copy.deepcopy(doc.raw))
        self.emu = emulator.from_api(copy.deepcopy(doc.raw))
        self.ours = ours
        self.lines, self.notes, self.seen = [], [], {}
        self.sent = []
        self.conflicts = []   # dicts, see _conflict
        self.deleted = 0      # blocks of the base that this push deletes
        self.lost = []        # deleted things that hold objects
        self.total = sum(len(units) for units in parsed['base'].values())
        live = dict((s.key, s) for s in self.doc.segments())
        for key, base in parsed['base'].items():
            mine = parsed['mine'][key]
            if key not in live:
                if [u.sig for u in base] != [u.sig for u in mine]:
                    raise GdocError('A tab, header or footnote you edited is gone from the '
                                    'document. Pull again.', CONFLICT)
                continue
            self._segment_merge(key, base, mine, _live_units(live[key]))

    def requests(self):
        return self.sent

    def apply(self, fn):
        batch = plan.Batch()
        fn(batch, self.doc)
        requests = batch.requests()
        if requests:
            self.emu.batch_update(copy.deepcopy(requests), None)
            self.sent.extend(requests)
            self.doc = model.Doc(self.emu.get())

    def _conflict(self, key, what, live, mine, after=None):
        """live: the live unit or None; mine: my markdown or ''; after: where,
        when the live block is gone (the next live unit, or None for the end)."""
        self.conflicts.append({'key': key, 'what': what, 'live': live, 'mine': mine,
                               'next': after})

    def _segment_merge(self, key, base, mine, live):
        to_mine, mine_new = align(base, mine)
        to_live, live_new = align(base, live)
        ops = []       # (block index, phase, fn): run from the last to the first
        inserts = {}   # block index -> [units]
        lines = []     # (position, text)

        def next_live(i):
            return next((live[to_live[j]] for j in range(i, len(base)) if j in to_live), None)

        def insert(i, units):
            after = next_live(i)
            k = after.k if after else len(_segment(self.doc, key).blocks)
            theirs = [live[j].sig for j in live_new.get(i, [])]
            for unit in units:
                if unit.sig in theirs:
                    theirs.remove(unit.sig)
                    continue
                _spec(unit)
                inserts.setdefault(k, []).append(unit)
                lines.append((k, 'insert %s' % _quote(unit)))

        def delete(was, now):
            self.deleted += 1
            if _objects(now):
                self.lost.append(_quote(now))

            def fn(batch, doc, k=now.k):
                seg = _segment(doc, key)
                note = blocks.delete_blocks(batch, seg, seg.blocks, k, k)
                if note:
                    self.notes.append(note)
            ops.append((now.k, 0, lambda k=now.k, f=fn: self.apply(f)))
            lines.append((now.k, 'delete %s' % _quote(was)))

        def change(was, now, new):
            if was.kind == 'p':
                ops.append((now.k, 0, lambda: change_paragraph(self.apply, key, now.k, was, new)))
                lines.append((now.k, Change('change ', *differ(was.line, new.line))))
            else:
                self._table_merge(key, was, now, new, ops, lines)

        for i, unit in enumerate(base):
            m = mine[to_mine[i]] if i in to_mine else None
            now = live[to_live[i]] if i in to_live else None
            if m is not None and m.sig == unit.sig:
                continue
            if unit.kind == 'keep':
                if now is None and m is None:
                    continue
                raise GdocError('You removed or edited the placeholder line "%s". It stands '
                                'for something markdown cannot hold. Put it back as pull wrote '
                                'it.' % short(unit.line, 60), NOT_FOUND)
            if m is None:
                if now is None:
                    continue
                if now.sig == unit.sig or self.ours:
                    delete(unit, now)
                else:
                    self._conflict(key, 'you deleted %s, the live text changed' % _quote(unit),
                                   now, '')
            elif now is None:
                if self.ours:
                    insert(i, [m])
                else:
                    self._conflict(key, 'you changed %s, it was deleted live' % _quote(unit),
                                   None, m.line, next_live(i))
            elif now.sig == m.sig:
                continue
            elif now.sig == unit.sig:
                change(unit, now, m)
            elif unit.kind == 'table' and m.kind == 'table':
                self._table_merge(key, unit, now, m, ops, lines)
            elif self.ours and now.kind == m.kind:
                change(now, now, m)
            else:
                self._conflict(key, '%s changed on both sides' % _quote(unit), now, m.line)
        for i in sorted(mine_new):
            insert(i, [mine[j] for j in mine_new[i]])

        for k, units in inserts.items():
            def fn(batch, doc, k=k, units=units):
                seg = _segment(doc, key)
                blocks.insert_blocks(batch, seg, seg.blocks, k, [_spec(u) for u in units])
            ops.append((k, 1, lambda f=fn: self.apply(f)))
        for _, _, run in sorted(ops, key=lambda o: (-o[0], o[1])):
            run()
        self.lines.extend(text for _, text in sorted(lines, key=lambda x: x[0]))

    def _table_merge(self, key, was, now, mine, ops, lines):
        base_rows, mine_rows = was.block['rows'], mine.block['rows']
        live_rows = now.block['rows']
        columns = len(base_rows[0])
        if len(mine_rows[0]) != columns:
            raise GdocError('A table has %d columns, your file has %d. Add or remove columns '
                            'with gdoc.py add-col or delete-col, then pull again.'
                            % (columns, len(mine_rows[0])), NOT_FOUND)
        if len(live_rows[0]) != columns:
            if not self.ours:
                self._conflict(key, 'a table got or lost a column live', now, mine.line)
                return
            raise GdocError('The live table has another number of columns. Pull again.', CONFLICT)
        base = [_Row(r, i) for i, r in enumerate(base_rows)]
        ours = [_Row(r, i) for i, r in enumerate(mine_rows)]
        theirs = [_Row(r, i) for i, r in enumerate(live_rows)]
        to_mine, mine_new = align(base, ours)
        to_live, live_new = align(base, theirs)
        k = now.k
        steps = []     # (row, phase, column, fn)
        keep = [list(r) for r in live_rows]   # my version, shown when there is a conflict
        dropped, added, clashes = set(), {}, []
        name = 'table "%s"' % short(' | '.join(c[0] for c in base_rows[0]), 30)

        def table_of(doc):
            return _segment(doc, key).blocks[k]

        def rows_may_move():
            table = table_of(self.doc)
            if table.merged():
                raise GdocError('%s has merged cells: rows cannot be added or removed here. '
                                'Use the browser.' % name, NOT_FOUND)

        def set_cell(r, c, old, new):
            def paras(doc):
                cell = table_of(doc).rows[r].cells[c]
                if len(cell.paras) != len(cell.blocks):
                    raise GdocError('A cell of %s cannot be edited here.' % name, NOT_FOUND)
                return cell.paras
            change_text(self.apply, paras, old, new)

        def delete_row(r):
            def fn(batch, doc):
                table = table_of(doc)
                batch.add(table.seg, table.start, table.start, [{'deleteTableRow': {
                    'tableCellLocation': {'tableStartLocation': table.seg.location(table.start),
                                          'rowIndex': r, 'columnIndex': 0}}}])
            self.apply(fn)

        def insert_row(r, row):
            def fn(batch, doc):
                table = table_of(doc)
                batch.add(table.seg, table.start, table.start, [{'insertTableRow': {
                    'tableCellLocation': {'tableStartLocation': table.seg.location(table.start),
                                          'rowIndex': max(r - 1, 0), 'columnIndex': 0},
                    'insertBelow': r > 0}}])
            self.apply(fn)
            for c in range(columns - 1, -1, -1):
                if row[c][0]:
                    set_cell(r, c, ('', [], {}), row[c])

        def add_rows(i, rows):
            at = next((to_live[j] for j in range(i, len(base)) if j in to_live), len(theirs))
            there = [theirs[j].sig for j in live_new.get(i, [])]
            for row in rows:
                if row.sig in there:
                    there.remove(row.sig)
                    continue
                for cell in row.row:
                    _no_objects(cell[2])
                rows_may_move()
                added.setdefault(at, []).append(row)
                lines.append((k, '%s: new row "%s"' % (name, short(row.text, 40))))

        for i, row in enumerate(base):
            m = ours[to_mine[i]] if i in to_mine else None
            r = to_live.get(i)
            if m is not None and m.sig == row.sig:
                continue
            if m is None:
                if r is None:
                    continue
                if theirs[r].sig == row.sig or self.ours:
                    rows_may_move()
                    if any(c[2] for c in theirs[r].row):
                        self.lost.append('a row of %s' % name)
                    steps.append((r, 0, 0, lambda r=r: delete_row(r)))
                    dropped.add(r)
                    lines.append((k, '%s: delete row "%s"' % (name, short(row.text, 40))))
                else:
                    clashes.append('you deleted the row "%s", it changed live'
                                   % short(row.text, 30))
                    dropped.add(r)
            elif r is None:
                if self.ours:
                    add_rows(i, [m])
                else:
                    clashes.append('the row "%s" you changed was deleted live'
                                   % short(row.text, 30))
                    at = next((to_live[j] for j in range(i, len(base)) if j in to_live),
                              len(theirs))
                    added_back = added.setdefault(('show', at), [])
                    added_back.append(m.row)
            else:
                for c in range(columns):
                    old, new, cur = row.row[c], m.row[c], theirs[r].row[c]
                    if _cell_sig(new) in (_cell_sig(old), _cell_sig(cur)):
                        continue
                    if _cell_sig(cur) != _cell_sig(old) and not self.ours:
                        clashes.append('the cell "%s" changed on both sides' % short(old[0], 30))
                        keep[r][c] = new
                        continue
                    start = cur if _cell_sig(cur) != _cell_sig(old) else old
                    keep[r][c] = new
                    steps.append((r, 0, -c, lambda r=r, c=c, a=start, b=new: set_cell(r, c, a, b)))
                    lines.append((k, Change('%s: cell ' % name, *differ(cur[0], new[0]))))
        for i in sorted(mine_new):
            add_rows(i, [ours[j] for j in mine_new[i]])
        for at, rows in list(added.items()):
            if isinstance(at, tuple):
                continue
            steps.append((at, 1, 0, lambda at=at, rows=rows: [
                insert_row(at, row.row) for row in reversed(rows)]))
        for _, _, _, run_step in sorted(steps, key=lambda s: (-s[0], s[1], s[2])):
            ops.append((k, 0, run_step))
        if clashes:
            shown = []
            for r in range(len(keep) + 1):
                shown.extend(added.get(('show', r), []))
                shown.extend(row.row for row in added.get(r, []))
                if r < len(keep) and r not in dropped:
                    shown.append(keep[r])
            self._conflict(key, '%s: %s' % (name, '; '.join(clashes)), now,
                           _table_md(shown))


def _table_md(rows):
    lines = ['| %s |' % ' | '.join(
        md.inline(c[0], c[1], c[2], br=('<vt>', '<br>')).replace('|', '\\|') for c in row)
        for row in rows]
    if lines:
        lines.insert(1, '|%s' % (' --- |' * len(rows[0])))
    return '\n'.join(lines)


# -- the file, the base and the two read commands ------------------------------

def _key_name(key):
    return '/'.join(key)


def _render(entries):
    """The text of a file from [(segment key, [markdown block, ...])]."""
    parts = []
    for key, lines in entries:
        body = md.join(lines)
        if len(entries) > 1:
            body = '<!-- segment: %s -->%s' % (_key_name(key), '\n' + body if body else '')
        parts.append(body)
    return '\n\n'.join(parts)


def _segments_of(doc, tab_id):
    return [s for s in doc.segments() if tab_id is None or s.tab.id == tab_id]


def _base_of(doc, tab_id):
    segments = [{'key': list(s.key), 'lines': [u.line for u in _live_units(s)]}
                for s in _segments_of(doc, tab_id)]
    digest = hashlib.sha1(json.dumps(segments).encode('ascii')).hexdigest()[:12]
    return digest, {'doc': doc.id, 'tab': tab_id, 'segments': segments}


def _cache(folder, name):
    path = os.path.join(journal.cache_dir(), folder, name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    return path


def _safe(doc_id):
    return re.sub(r'[^\w-]', '_', doc_id)


def _write(path, text):
    with open(path + '.tmp', 'w', encoding='utf-8', newline='\n') as f:
        f.write(text)
    os.replace(path + '.tmp', path)


def _read(path):
    try:
        with open(path, encoding='utf-8-sig') as f:
            return f.read().replace('\r\n', '\n')
    except (OSError, UnicodeDecodeError) as exc:
        raise GdocError('Cannot read %s: %s' % (path, exc), NOT_FOUND)


def _backup(path, doc_id):
    if os.path.exists(path):
        name = '%s-%d.md' % (_safe(doc_id), time.time() * 1000)
        _write(_cache('backup', name), _read(path))


def save(path, doc_id, doc, tab_id, entries=None):
    """Write the base snapshot and the file. Returns (blocks, characters)."""
    digest, base = _base_of(doc, tab_id)
    base['doc'] = doc_id
    _write(_cache('base', '%s-%s.json' % (_safe(doc_id), digest)), json.dumps(base))
    if entries is None:
        entries = [(tuple(s['key']), s['lines']) for s in base['segments']]
    text = '<!-- gdoc: %s base %s -->\n\n%s\n' % (doc_id, digest, _render(entries))
    _write(path, text)
    return sum(len(s['lines']) for s in base['segments']), len(text)


def load(path):
    """Everything a merge needs from my file and its base."""
    text = _read(path)
    first, _, rest = text.partition('\n')
    head = _HEADER.match(first)
    if not head:
        raise GdocError('%s does not start with the gdoc line that pull writes. Pull again '
                        'and move your edits over.' % path, NOT_FOUND)
    doc_id, digest = head.group(1), head.group(2)
    try:
        with open(_cache('base', '%s-%s.json' % (_safe(doc_id), digest)), encoding='utf-8') as f:
            base = json.load(f)
    except (OSError, ValueError):
        raise GdocError('The base snapshot of this file is not in the cache (another machine, '
                        'or a cleared cache). Pull into a new file and move your edits over.',
                        NOT_FOUND)
    keys = [tuple(s['key']) for s in base['segments']]
    pieces = {}
    if len(keys) == 1:
        pieces[keys[0]] = rest
    else:
        parts = _SEGMENT.split(rest)
        if parts[0].strip():
            raise GdocError('There is text above the first "<!-- segment: ... -->" line.',
                            NOT_FOUND)
        names = dict((_key_name(k), k) for k in keys)
        for name, body in zip(parts[1::2], parts[2::2]):
            if name not in names or names[name] in pieces:
                raise GdocError('Unknown or repeated segment line "%s".' % name, NOT_FOUND)
            pieces[names[name]] = body
        missing = [_key_name(k) for k in keys if k not in pieces]
        if missing:
            raise GdocError('The line "<!-- segment: %s -->" is gone. Put it back.'
                            % missing[0], NOT_FOUND)
    parsed = {'base': {}, 'mine': {}}
    comments = []
    for s in base['segments']:
        key = tuple(s['key'])
        parsed['base'][key] = _units('\n\n'.join(s['lines']))[0]
        parsed['mine'][key], found = _units(pieces[key])
        comments.extend(found)
    return doc_id, base.get('tab'), parsed, comments


def _size(characters):
    return '%.1f kB' % (characters / 1024.0) if characters >= 1024 else '%d B' % characters


def build_parser(command):
    p = Parser(prog='gdoc.py ' + command)
    if command == 'pull':
        p.add_argument('words', nargs='*', help='DOC')
        p.add_argument('-o', '--out')
    else:
        p.add_argument('words', nargs='*', help='FILE.md')
        p.add_argument('--ours', action='store_true', help='on a conflict my file wins')
        p.add_argument('--allow-delete', action='store_true')
    if command == 'push':
        p.add_argument('--dry-run', action='store_true')
        p.add_argument('--no-verify', action='store_true')
    commands._common(p)
    return p


def run(command, argv, api=None, out=None):
    from .cli import backend, parse_doc
    out = out or sys.stdout
    args = build_parser(command).parse_intermixed_args(argv)
    words = list(args.words)
    if command == 'pull':
        ref = args.id or (words.pop(0) if words else None)
        if not ref or words:
            raise GdocError('gdoc.py pull DOC [-o FILE.md]', NOT_FOUND)
        doc_id, url_tab = parse_doc(ref)
        api = api or backend(args, doc_id)
        doc = model.Doc(api.get(doc_id))
        tab = doc.tab(args.tab or url_tab)
        path = args.out or _safe(doc_id) + '.md'
        _backup(path, doc_id)
        count, size = save(path, doc_id, doc, tab.id if tab else None)
        out.write('OK %s (%d blocks, %s)\n' % (path, count, _size(size)))
        return OK
    if len(words) != 1:
        raise GdocError('gdoc.py %s FILE.md' % command, NOT_FOUND)
    return _merge(command, args, words[0], api, out)


def _merge(command, args, path, api, out):
    from .cli import backend
    doc_id, tab_id, parsed, comments = load(path)
    dry = command == 'diff' or args.dry_run
    marked = [c for c in comments if c.startswith(_CONFLICT)]
    if marked and command == 'push' and not args.ours:
        raise GdocError('%d conflict comment%s still in %s. Decide what the block below should '
                        'say, delete the comment, push again.'
                        % (len(marked), ' is' if len(marked) == 1 else 's are', path), CONFLICT)
    api = api or backend(args, doc_id)
    last = []

    def make(doc):
        p = Plan(doc, parsed, args.ours)
        if p.lost and not args.allow_delete:
            problem = 'This deletes %s, which holds an image, chip or footnote.' % p.lost[0]
        elif p.deleted * 5 > p.total and not args.allow_delete:
            problem = 'This deletes %d of %d blocks (more than 20%%).' % (p.deleted, p.total)
        else:
            problem = None
        if problem:
            problem += ' Push with --allow-delete if that is what you want.'
            if not dry:
                raise GdocError(problem, NOT_FOUND)
            p.notes.append(problem)
        if len(comments) > len(marked):
            p.notes.append('Comment lines of your own are not sent.')
        old = set(u.line for units in parsed['base'].values() for u in units)
        p.notes += md.unshown('\n'.join(u.line for units in parsed['mine'].values() for u in units
                                        if u.line not in old))
        last[:] = [p]
        return p

    if command == 'diff':
        make(model.Doc(api.get(doc_id)))
        return _diff_report(last[0], out, args.json)
    result = commands.send(api, doc_id, make, args.dry_run,
                           not args.no_verify)
    done = last[0]
    for c in done.conflicts:
        result['notes'].append('CONFLICT %s' % c['what'])
    code = commands.report(result, doc_id, args.json, out)
    if args.dry_run or result.get('failed'):
        return CONFLICT if done.conflicts and code == OK else code
    _backup(path, doc_id)
    _rewrite(path, doc_id, model.Doc(api.get(doc_id)), tab_id, done)
    if done.conflicts:
        if not args.json:
            out.write('%d conflict(s): see the comments in %s\n' % (len(done.conflicts), path))
        return CONFLICT
    return code


def _diff_report(done, out, as_json):
    lines = done.lines + ['CONFLICT %s' % c['what'] for c in done.conflicts]
    code = CONFLICT if done.conflicts else OK
    if as_json:
        out.write(json.dumps({'changes': done.lines, 'conflicts': [
            c['what'] for c in done.conflicts], 'notes': done.notes},
            ensure_ascii=False, separators=(',', ':')) + '\n')
        return code
    if not lines:
        out.write('No changes to push.\n')
    for line in lines[:CAP]:
        out.write('%s\n' % line)
    if len(lines) > CAP:
        out.write('and %d more\n' % (len(lines) - CAP))
    for note in done.notes:
        out.write('NOTE %s\n' % note)
    return code


def _comment(live):
    if live is None:
        return '%s this block was deleted live. Delete this comment to add yours again. -->' \
            % _CONFLICT
    return '%s live now says\n%s\n-->' % (_CONFLICT, live.line.replace('-->', '--&gt;'))


def _rewrite(path, doc_id, doc, tab_id, done):
    """The file from the live document, my side of each conflict put back."""
    entries = []
    for seg in _segments_of(doc, tab_id):
        new = _live_units(seg)
        lines = [u.line for u in new]
        mine = [c for c in done.conflicts if c['key'] == seg.key]
        if mine:
            wanted = [c['live'] or c['next'] for c in mine]
            old = [u for u in wanted if u is not None]
            where = {}
            for unit in old:
                same = [j for j, u in enumerate(new) if u.sig == unit.sig]
                if not same:  # a table with rows or cells of mine: the closest block
                    same = [j for j, u in enumerate(new) if u.kind == unit.kind]
                if same:
                    where[id(unit)] = min(same, key=lambda j: (
                        -difflib.SequenceMatcher(None, new[j].text, unit.text).ratio(),
                        abs(new[j].k - unit.k)))
            before, instead = {}, {}
            for c, unit in zip(mine, wanted):
                j = where.get(id(unit), len(new)) if unit is not None else len(new)
                if c['live'] is None:
                    before.setdefault(j, []).extend([_comment(None), c['mine']])
                else:
                    instead[j] = [_comment(c['live'])] + ([c['mine']] if c['mine'] else [])
            lines = []
            for j in range(len(new) + 1):
                lines.extend(before.get(j, []))
                if j < len(new):
                    lines.extend(instead.get(j, [new[j].line]))
        entries.append((seg.key, lines))
    save(path, doc_id, doc, tab_id, entries)
