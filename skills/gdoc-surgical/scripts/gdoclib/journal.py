# python-ok: public skill, runs on strangers' machines with no build step; plugin directories reject binaries
"""The local cache folder and the write journal behind `undo`.

After a write, the journal keeps the changed parts as they were before and
after. `undo` puts the "before" back, only where the document still reads like
the "after". It never recreates an image or a chip.
"""
import difflib
import json
import os

from . import CONFLICT, GdocError, model, plan, u16
from .blocks import (PRESETS, TEXT_FIELDS, delete_blocks, fill_cell, insert_blocks,
                     para_spec, paragraph_style, text_style)

KEEP = 10
_OBJECT_IDS = ('inlineObjectId', 'personId', 'richLinkId', 'footnoteId', 'dateId')


def cache_dir():
    return os.environ.get('GDOC_SURGICAL_CACHE') or os.path.join(
        os.path.expanduser('~'), '.cache', 'gdoc-surgical')


# -- records ------------------------------------------------------------------

def record_of(block):
    """A block as plain JSON: what undo compares and puts back."""
    if isinstance(block, model.Para):
        runs = []
        for a, b, style, _ in block.runs:
            if runs and runs[-1][1] == a and runs[-1][2] == style:
                runs[-1][1] = b
            else:
                runs.append([a, b, style])
        objs = []
        for i in sorted(block.objs):
            kind, _, payload = block.objs[i]
            ident = next((payload[k] for k in _OBJECT_IDS if payload.get(k)), '')
            objs.append([kind, ident])
        return {'k': 'p', 'text': block.text, 'runs': runs, 'objs': objs,
                'ps': dict((k, v) for k, v in block.pstyle.items() if k != 'headingId'),
                'list': ([block.list_kind, block.level]
                         if block.bullet is not None else None)}
    if isinstance(block, model.Table):
        return {'k': 't', 'rows': [[[record_of(b) for b in c.blocks] for c in r.cells]
                                   for r in block.rows]}
    return {'k': 'o', 'kind': block.kind}


def records(blocks):
    return [record_of(b) for b in blocks]


def _sig(record):
    return json.dumps(record, sort_keys=True)


def _opcodes(a, b):
    return difflib.SequenceMatcher(None, [_sig(x) for x in a], [_sig(x) for x in b],
                                   autojunk=False).get_opcodes()


# -- the journal file ---------------------------------------------------------

def _path(doc_id):
    name = ''.join(c if c.isalnum() or c in '-_' else '_' for c in doc_id)
    return os.path.join(cache_dir(), 'journal', name + '.json')


def load(doc_id):
    try:
        with open(_path(doc_id), encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return []


def _save(doc_id, entries):
    path = _path(doc_id)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd = os.open(path + '.tmp', os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as f:
        json.dump(entries[-KEEP:], f)
    os.replace(path + '.tmp', path)


def record(doc_id, before, after, lines):
    """Remember one write. `after` is None when we cannot tell what was ours."""
    entry = {'lines': lines, 'back': [getattr(line, 'back', line) for line in lines]}
    if after is None:
        entry['unavailable'] = True
    else:
        live = dict((s.key, s) for s in after.segments())
        entry['segments'] = []
        for seg in before.segments():
            a = records(seg.blocks)
            b = records(live[seg.key].blocks) if seg.key in live else []
            if a != b:
                entry['segments'].append({'key': list(seg.key), 'before': a, 'after': b})
    _save(doc_id, load(doc_id) + [entry])


def drop_last(doc_id):
    _save(doc_id, load(doc_id)[:-1])


# -- undo ----------------------------------------------------------------------

def _refuse(why):
    raise GdocError('Undo refused, nothing written. %s Use version history in the browser '
                    'to go back.' % why, CONFLICT)


def _edited(record_):
    text = ''
    if record_ and record_['k'] == 'p':
        text = ' at "%s"' % record_['text'].strip()[:50]
    _refuse('Somebody changed the same place after that write%s.' % text)


def _same_shape(a, b):
    return (a['k'] == 't' and b['k'] == 't' and len(a['rows']) == len(b['rows'])
            and [len(r) for r in a['rows']] == [len(r) for r in b['rows']])


def _pairable(a, b):
    """Can the live block `a` be turned into `b` where it stands?"""
    if a['k'] == 'p' and b['k'] == 'p':
        return a['objs'] == b['objs']
    return a['k'] == 't' and b['k'] == 't'


def _locate(after, live, j1, j2):
    """Where after[j1:j2] is in the live blocks: (k1, k2). Refuses if it moved apart."""
    ops = _opcodes(after, live)
    if j1 == j2:
        for tag, a1, a2, b1, b2 in ops:
            if tag == 'equal' and (a1 < j1 < a2 or (j1 == a1 == 0 and b1 == 0)
                                   or (j1 == a2 == len(after) and b2 == len(live))):
                return j1 - a1 + b1, j1 - a1 + b1
        if not after and not live:
            return 0, 0
        _edited(after[min(j1, len(after) - 1)] if after else None)
    found = []
    for j in range(j1, j2):
        for tag, a1, a2, b1, b2 in ops:
            if a1 <= j < a2 and (tag == 'equal' or (tag == 'replace' and a2 - a1 == b2 - b1)):
                found.append(j - a1 + b1)
                break
        else:
            _edited(after[j])
    if found != list(range(found[0], found[0] + len(found))):
        _edited(after[j1])
    return found[0], found[-1] + 1


def _merge_table(before, after, live):
    """The live table with our changed cells put back, or refuse."""
    if not (_same_shape(before, after) and _same_shape(after, live)):
        if after != live:
            _edited(None)
        return before
    rows = []
    for br, ar, lr in zip(before['rows'], after['rows'], live['rows']):
        row = []
        for b, a, l in zip(br, ar, lr):
            if b == a:
                row.append(l)
            elif a == l:
                row.append(b)
            else:
                _edited(l[0] if l else None)
        rows.append(row)
    return {'k': 't', 'rows': rows}


def _spec(rec):
    if rec['k'] == 'o':
        _refuse('It would have to recreate a table of contents or similar.')
    if rec['k'] == 't':
        rows = [[[_spec(p) for p in cell] for cell in row] for row in rec['rows']]
        if any(p['kind'] != 'p' for row in rows for cell in row for p in cell):
            _refuse('It would have to recreate a table inside a table.')
        return {'kind': 't', 'rows': rows}
    if rec['objs']:
        _refuse('It would have to recreate an image or a chip, which the Docs API cannot do.')
    text = rec['text'][:-1]
    styles = [(a, min(b, len(text)), s) for a, b, s in rec['runs'] if s and a < len(text)]
    return para_spec(text, styles, rec['ps'],
                     tuple(rec['list']) if rec['list'] else None)


class Rewind(object):
    """Undo as a batch. Every step is planned on the predicted result of the
    steps before it, so the indexes need no arithmetic of their own."""

    def __init__(self, doc, entry, predict):
        self.doc, self.predict = doc, predict
        self.out = []
        self.seen, self.notes = {}, []
        self.lines = ['undo: %s' % line for line in entry.get('back') or entry['lines']]
        for part in entry['segments']:
            self._segment(tuple(part['key']), part['before'], part['after'])

    def requests(self):
        return self.out

    def seg(self, key):
        for s in self.doc.segments():
            if s.key == key:
                return s
        _refuse('A header, footer, footnote or tab of that write is gone.')

    def send(self, requests):
        if not requests:
            return
        self.out.extend(requests)
        self.doc = self.predict(self.doc, requests)
        if self.doc is None:
            _refuse('It could not be planned safely.')

    def step(self, build):
        batch = plan.Batch()
        build(batch)
        self.send(batch.requests())

    # -- one segment --------------------------------------------------------

    def _segment(self, key, before, after):
        live = records(self.seg(key).blocks)
        expected = list(live)
        regions = []
        for tag, i1, i2, j1, j2 in _opcodes(before, after):
            if tag == 'equal':
                continue
            k1, k2 = _locate(after, live, j1, j2)
            old, new, now = before[i1:i2], after[j1:j2], live[k1:k2]
            pre = suf = 0
            while pre < min(len(old), len(new)) and _pairable(new[pre], old[pre]):
                pre += 1
            while (suf < min(len(old), len(new)) - pre
                   and _pairable(new[-1 - suf], old[-1 - suf])):
                suf += 1
            want = list(old)
            pairs = [(n, n) for n in range(pre)]
            pairs += [(len(old) - 1 - n, len(new) - 1 - n) for n in range(suf)]
            for i, j in pairs:
                if old[i]['k'] == 't':
                    want[i] = _merge_table(old[i], new[j], now[j])
                elif new[j] != now[j]:
                    _edited(now[j])
            paired = set(j for _, j in pairs)
            for j in range(len(new)):
                if j not in paired and new[j] != now[j]:
                    _edited(now[j])
            regions.append((k1, k2, want, pre, suf))
            expected[k1:k2] = want
        # From the last region up, so the block numbers above stay true.
        for k1, k2, want, pre, suf in sorted(regions, key=lambda r: (-r[0], -r[1])):
            self._region(key, k1, k2, want, pre, suf)
        self._finish(key, expected)

    def _region(self, key, k1, k2, want, pre, suf):
        for n in range(suf):
            self._restore(key, k2 - 1 - n, want[len(want) - 1 - n])
        a, b = k1 + pre, k2 - suf
        middle = want[pre:len(want) - suf]
        # before any delete, so what cannot be recreated is refused by name
        specs = [_spec(r) for r in middle]
        if b > a:
            self.step(lambda batch: delete_blocks(batch, self.seg(key),
                                                  self.seg(key).blocks, a, b - 1))
        if middle:
            self.step(lambda batch: insert_blocks(batch, self.seg(key),
                                                  self.seg(key).blocks, a, specs))
        for n in range(pre):
            self._restore(key, k1 + n, want[n])

    def _finish(self, key, expected):
        """Fix styles the structural steps inherited, then insist on the result."""
        now = records(self.seg(key).blocks)
        # A deleted table at the end can leave one empty line too many.
        if (len(now) == len(expected) + 1
                and all(x['k'] == 'p' and x['text'] == '\n' for x in now[-2:])):
            seg = self.seg(key)
            spare = seg.blocks[-2]
            self.send([{'deleteContentRange': {'range': seg.range(spare.start, spare.end)}}])
            now = records(self.seg(key).blocks)
        if len(now) == len(expected):
            for k in range(len(now)):
                if now[k] != expected[k] and _pairable(now[k], expected[k]):
                    self._restore(key, k, expected[k])
        if records(self.seg(key).blocks) != expected:
            _refuse('That part cannot be put back exactly.')

    # -- one block ----------------------------------------------------------

    def _restore(self, key, k, want):
        block = self.seg(key).blocks[k]
        if record_of(block) == want:
            return
        if isinstance(block, model.Para):
            self._para(key, lambda: self.seg(key).blocks[k], want)
        else:
            self._table(key, k, want)

    def _para(self, key, get, want):
        """Turn the paragraph get() into the record `want`, in place."""
        block = get()
        seg = self.seg(key)
        if block.text != want['text']:
            flow = model.Flow(seg, [block])
            olds, news = block.text[:-1].split(model.OBJ), want['text'][:-1].split(model.OBJ)
            if len(olds) != len(news):
                _refuse('It would have to recreate an image or a chip.')
            batch, at = plan.Batch(), 0
            for old, new in zip(olds, news):
                if old != new:
                    plan.edit_flow(batch, flow, at, at + len(old), new)
                at += len(old) + 1
            self.send(batch.requests())
        block = get()
        seg = self.seg(key)
        start = block.start
        requests = []
        now = record_of(block)
        if now['list'] != want['list']:
            if block.bullet is not None:
                requests.append({'deleteParagraphBullets':
                                 {'range': seg.range(start, start + 1)}})
            if want['list']:
                kind, level = want['list']
                if level:
                    requests.append({'insertText': {'location': seg.location(start),
                                                    'text': '\t' * level}})
                requests.append({'createParagraphBullets': {
                    'range': seg.range(start, start + 1), 'bulletPreset': PRESETS[kind]}})
        self.send(requests)
        block = get()
        seg = self.seg(key)
        start, end = block.start, block.end
        requests = []
        if record_of(block)['ps'] != want['ps']:
            requests.append(paragraph_style(seg, start, end, want['ps'],
                                            list(record_of(block)['ps'])))
        if record_of(block)['runs'] != want['runs']:
            text = want['text']
            requests.append(text_style(seg, start, end, {}, TEXT_FIELDS))
            for a, b, style in want['runs']:
                if style:
                    requests.append(text_style(seg, start + u16(text[:a]),
                                               start + u16(text[:b]), style))
        self.send(requests)

    # -- tables -------------------------------------------------------------

    def _table(self, key, k, want):
        table = self.seg(key).blocks[k]
        now = record_of(table)
        if not _same_shape(now, want):
            if table.merged():
                _refuse('The table has merged cells.')
            if not self._reshape(key, k, now, want):
                _refuse('The table changed its shape in a way that cannot be reversed.')
            now = record_of(self.seg(key).blocks[k])
        for r, row in enumerate(want['rows']):
            for c, cell in enumerate(row):
                if now['rows'][r][c] != cell:
                    self._cell(key, k, r, c, cell)

    def _cell(self, key, k, r, c, want):
        self._blocks(key, lambda: self.seg(key).blocks[k].rows[r].cells[c].blocks, want)

    def _blocks(self, key, blocks, want):
        """Make the content of one cell, returned by blocks(), read like `want`."""
        have = records(blocks())
        if len(have) == len(want) and all(_pairable(a, b) for a, b in zip(have, want)):
            for n in range(len(want) - 1, -1, -1):
                if have[n] == want[n]:
                    continue
                if want[n]['k'] == 'p':
                    self._para(key, lambda n=n: blocks()[n], want[n])
                    continue
                # a table inside this cell: same shape, text changed inside it
                if not _same_shape(have[n], want[n]):
                    _refuse('A table inside a table changed its shape.')
                for r, row in enumerate(want[n]['rows']):
                    for c, cell in enumerate(row):
                        self._blocks(key, lambda n=n, r=r, c=c:
                                     blocks()[n].rows[r].cells[c].blocks, cell)
            return
        if any(x['k'] != 'p' for x in have + want):
            _refuse('It would have to recreate a table inside a table.')
        if any(x['objs'] for x in have):
            _refuse('A cell holds an image or a chip.')
        specs = [_spec(x) for x in want]
        seg = self.seg(key)
        start, end = blocks()[0].start, blocks()[-1].end - 1
        if end > start:
            self.send([{'deleteContentRange': {'range': seg.range(start, end)}}])
            seg = self.seg(key)
        self.send(fill_cell(seg, blocks()[0].start, specs))
        have = records(blocks())
        if len(have) == len(want):
            for n in range(len(want) - 1, -1, -1):
                if have[n] != want[n]:
                    self._para(key, lambda n=n: blocks()[n], want[n])

    def _reshape(self, key, k, now, want):
        """Add or remove rows or columns. False when that is not all that changed."""
        width = lambda t: set(len(r) for r in t['rows'])
        if width(now) == width(want) and len(width(now)) == 1:
            return self._lines(key, k, now['rows'], want['rows'], True)
        if len(now['rows']) == len(want['rows']):
            turn = lambda t: [list(col) for col in zip(*t['rows'])]
            return self._lines(key, k, turn(now), turn(want), False)
        return False

    def _lines(self, key, k, now, want, rows):
        """Delete and insert rows or columns. Lines that share a cell stay where
        they are, their other cells are written by the caller."""
        n, m = len(now), len(want)

        def score(i, j):
            same = sum(_sig(x) == _sig(y) for x, y in zip(now[i], want[j]))
            return same + 0.001 if same else 0

        best = [[0] * (m + 1) for _ in range(n + 1)]
        for i in range(n - 1, -1, -1):
            for j in range(m - 1, -1, -1):
                s = score(i, j)
                best[i][j] = max(best[i + 1][j], best[i][j + 1],
                                 best[i + 1][j + 1] + s if s else 0)
        steps, i, j = [], 0, 0
        while i < n or j < m:
            s = score(i, j) if i < n and j < m else 0
            if s and best[i][j] == best[i + 1][j + 1] + s:
                i, j = i + 1, j + 1
            elif i < n and (j == m or best[i][j] == best[i + 1][j]):
                steps.append((i, None))
                i += 1
            else:
                steps.append((i, j))
                j += 1
        if len(steps) >= n + m:
            return False  # nothing in common: not the same table
        for i, j in reversed(steps):
            if j is None:
                seg = self.seg(key)
                self.send([{'deleteTable%s' % ('Row' if rows else 'Column'): {
                    'tableCellLocation': self._at(seg, k, i, rows)}}])
            else:
                self._add_line(key, k, i, want[j], rows)
        return True

    def _at(self, seg, k, i, rows):
        return {'tableStartLocation': seg.location(seg.blocks[k].start),
                'rowIndex': i if rows else 0, 'columnIndex': 0 if rows else i}

    def _add_line(self, key, k, i, cells, rows):
        """Insert one row or column so that it becomes number i, and fill it."""
        specs = [[_spec(p) for p in cell] for cell in cells]
        if any(p['kind'] != 'p' for cell in specs for p in cell):
            _refuse('It would have to recreate a table inside a table.')
        seg = self.seg(key)
        after = i > 0
        where = i - 1 if after else 0
        name = 'insertTableRow' if rows else 'insertTableColumn'
        side = 'insertBelow' if rows else 'insertRight'
        self.send([{name: {'tableCellLocation': self._at(seg, k, where, rows), side: after}}])
        seg = self.seg(key)
        table = seg.blocks[k]
        requests = []
        for n in range(len(specs) - 1, -1, -1):
            row, col = (i, n) if rows else (n, i)
            index = table.rows[row].cells[col].blocks[0].start
            requests.extend(fill_cell(seg, index, specs[n]))
        self.send(requests)


def plan_undo(doc, doc_id, predict):
    """make(live document) for the last write recorded for doc_id."""
    entries = load(doc_id)
    if not entries:
        raise GdocError('Nothing to undo: no write to this document was made from this '
                        'machine.', CONFLICT)
    entry = entries[-1]
    if entry.get('unavailable'):
        _refuse('The last write cannot be told apart from other changes made at that moment.')
    return Rewind(doc, entry, predict)
