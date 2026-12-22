# python-ok: public skill, runs on strangers' machines with no build step; plugin directories reject binaries
"""A small in-memory Google Docs service with the real index rules.

Used by `DOC = demo` and by the tests. A segment is a list with one item per
document index, so index arithmetic is the list position:

    ['c', utf16_unit, textStyle]      ['o', element, textStyle]
    ['n', textStyle, paragraphStyle, bullet]     the newline ending a paragraph
    ['sb']                            the section break at index 0 of a body
    ['T', columns] ['R'] ['C', cellStyle] ['E']  table start, row, cell, table end
    ['X', element] ['x'] ...          an opaque element such as a table of contents

This is a model of the service, not the service. It is strict where the real
one is known to be strict.
"""
import copy
import hashlib
import json
import os

from . import u16

LIST_GLYPHS = {
    'bullet': {'glyphSymbol': '\u25cf'},
    'number': {'glyphType': 'DECIMAL'},
    'checkbox': {'glyphType': 'GLYPH_TYPE_UNSPECIFIED'},
}


class EmuError(Exception):
    def __init__(self, status, message):
        Exception.__init__(self, message)
        self.status = status
        self.message = message


def _units(text):
    for ch in text:
        if ch > '\uffff':
            code = ord(ch) - 0x10000
            yield chr(0xd800 + (code >> 10))
            yield chr(0xdc00 + (code & 0x3ff))
        else:
            yield ch


def _join(units):
    text = ''.join(units)
    return text.encode('utf-16-le', 'surrogatepass').decode('utf-16-le', 'surrogatepass')


def _is_low(item):
    return item[0] == 'c' and '\udc00' <= item[1] <= '\udfff'


def _clean(text):
    return ''.join(c for c in text
                   if c in '\n\t\x0b' or not (c < ' ' or '\ue000' <= c <= '\uf8ff'))


# -- loading from API JSON ----------------------------------------------------

def items_from_content(content):
    """Build the item list of a segment from a `content` array of the API."""
    items = []

    def walk(elements):
        for el in elements:
            if 'sectionBreak' in el:
                items.append(['sb'])
            elif 'paragraph' in el:
                para = el['paragraph']
                flat = []
                for e in para.get('elements', []):
                    if 'textRun' in e:
                        style = e['textRun'].get('textStyle', {})
                        flat.extend(['c', u, style] for u in _units(e['textRun']['content']))
                    else:
                        value = dict((k, v) for k, v in e.items()
                                     if k not in ('startIndex', 'endIndex'))
                        style = next(iter(value.values()), {}).get('textStyle', {})
                        width = e.get('endIndex', 1) - e.get('startIndex', 0)
                        flat.append(['o', value, style])
                        flat.extend(['x'] for _ in range(width - 1))
                if flat and flat[-1][0] == 'c' and flat[-1][1] == '\n':
                    flat[-1] = ['n', flat[-1][2], para.get('paragraphStyle', {}),
                                para.get('bullet')]
                else:
                    flat.append(['n', {}, para.get('paragraphStyle', {}), para.get('bullet')])
                items.extend(flat)
            elif 'table' in el:
                table = el['table']
                items.append(['T', table.get('columns', 0)])
                for row in table.get('tableRows', []):
                    items.append(['R'])
                    for cell in row.get('tableCells', []):
                        items.append(['C', cell.get('tableCellStyle', {})])
                        walk(cell.get('content', []))
                items.append(['E'])
            else:
                width = el.get('endIndex', 1) - el.get('startIndex', 0)
                items.append(['X', dict((k, v) for k, v in el.items()
                                        if k not in ('startIndex', 'endIndex'))])
                items.extend(['x'] for _ in range(width - 1))

    walk(content)
    return items


# -- rendering to API JSON ----------------------------------------------------

def content_from_items(items):
    def stamp(d, start, end):
        if start:
            d['startIndex'] = start
        d['endIndex'] = end
        return d

    def paragraph(i):
        start = i
        elements = []
        run_start, run_style, buf = i, None, []

        def flush(end):
            if buf:
                run = {'content': _join(buf), 'textStyle': copy.deepcopy(run_style)}
                elements.append(stamp({'textRun': run}, run_start, end))
                del buf[:]

        while True:
            it = items[i]
            if it[0] == 'c':
                if buf and it[2] != run_style:
                    flush(i)
                if not buf:
                    run_start, run_style = i, it[2]
                buf.append(it[1])
                i += 1
            elif it[0] == 'o':
                flush(i)
                width = 1
                while items[i + width][0] == 'x':
                    width += 1
                elements.append(stamp(copy.deepcopy(it[1]), i, i + width))
                i += width
            elif it[0] == 'n':
                if buf and it[1] != run_style:
                    flush(i)
                if not buf:
                    run_start, run_style = i, it[1]
                buf.append('\n')
                i += 1
                flush(i)
                para = {'elements': elements, 'paragraphStyle': copy.deepcopy(it[2])}
                if it[3] is not None:
                    para['bullet'] = copy.deepcopy(it[3])
                return stamp({'paragraph': para}, start, i), i
            else:
                raise EmuError(500, 'emulator: broken paragraph at %d' % i)

    def blocks(i, stop):
        out = []
        while i < len(items) and items[i][0] not in stop:
            kind = items[i][0]
            if kind == 'sb':
                out.append(stamp({'sectionBreak': {}}, i, i + 1))
                i += 1
            elif kind == 'T':
                start, cols = i, items[i][1]
                i += 1
                rows = []
                while items[i][0] == 'R':
                    r_start = i
                    i += 1
                    cells = []
                    while items[i][0] == 'C':
                        c_start, style = i, items[i][1]
                        content, i = blocks(i + 1, ('C', 'R', 'E'))
                        cells.append(stamp({'content': content,
                                            'tableCellStyle': copy.deepcopy(style)}, c_start, i))
                    rows.append(stamp({'tableCells': cells}, r_start, i))
                i += 1
                out.append(stamp({'table': {'rows': len(rows), 'columns': cols,
                                            'tableRows': rows}}, start, i))
            elif kind == 'X':
                width = 1
                while i + width < len(items) and items[i + width][0] == 'x':
                    width += 1
                out.append(stamp(copy.deepcopy(items[i][1]), i, i + width))
                i += width
            else:
                para, i = paragraph(i)
                out.append(para)
        return out, i

    return blocks(0, ())[0]


# -- edits on one segment -----------------------------------------------------

def tables(items):
    """[(start, end_exclusive)] of every table, outer and nested."""
    out, stack = [], []
    for i, it in enumerate(items):
        if it[0] == 'T':
            stack.append(i)
        elif it[0] == 'E':
            out.append((stack.pop(), i + 1))
    return out


def table_rows(items, start):
    """[[(cell_start, cell_end)]] and row ranges of the table at `start`."""
    rows, depth, i = [], 0, start + 1
    while True:
        kind = items[i][0]
        if kind == 'T':
            depth += 1
        elif kind == 'E':
            if not depth:
                break
            depth -= 1
        elif not depth and kind == 'R':
            rows.append({'start': i, 'cells': []})
        elif not depth and kind == 'C':
            rows[-1]['cells'].append([i, None])
        i += 1
    for n, row in enumerate(rows):
        row['end'] = rows[n + 1]['start'] if n + 1 < len(rows) else i
        for c, cell in enumerate(row['cells']):
            cell[1] = row['cells'][c + 1][0] if c + 1 < len(row['cells']) else row['end']
    return rows, i + 1


class Tabbed(object):
    """One tab of an emulated document."""

    def __init__(self, data):
        self.data = data

    def segment(self, seg_id):
        seg = self.data['segments'].get(seg_id or '')
        if seg is None:
            raise EmuError(400, 'Segment with ID %s was not found.' % seg_id)
        return seg['items']


class EmuDoc(object):
    """An emulated document. `data` is plain JSON and can be saved."""

    def __init__(self, data):
        self.data = data
        data.setdefault('rev', 1)
        data.setdefault('next_id', 1)
        data.setdefault('history', [])
        data.setdefault('comments', [])
        self.log = []

    # -- identity ----------------------------------------------------------

    def revision_id(self, rev=None):
        rev = self.data['rev'] if rev is None else rev
        seed = '%s:%d' % (self.data['documentId'], rev)
        return hashlib.sha1(seed.encode('utf-8')).hexdigest()[:24]

    def new_id(self, prefix):
        n = self.data['next_id']
        self.data['next_id'] = n + 1
        return '%s.%d' % (prefix, n)

    def tab(self, tab_id):
        tabs = self.data['tabs']
        if not tab_id:
            return tabs[0]
        for t in tabs:
            if t['tabId'] == tab_id:
                return t
        raise EmuError(400, 'Tab with ID %s was not found.' % tab_id)

    # -- read --------------------------------------------------------------

    def _tab_content(self, tab):
        out = {'body': None, 'headers': {}, 'footers': {}, 'footnotes': {},
               'lists': copy.deepcopy(tab.get('lists', {})),
               'inlineObjects': copy.deepcopy(tab.get('inlineObjects', {}))}
        groups = {'header': ('headers', 'headerId'), 'footer': ('footers', 'footerId'),
                  'footnote': ('footnotes', 'footnoteId')}
        for seg_id, seg in tab['segments'].items():
            content = content_from_items(seg['items'])
            if seg['kind'] == 'body':
                out['body'] = {'content': content}
            else:
                group, key = groups[seg['kind']]
                out[group][seg_id] = {key: seg_id, 'content': content}
        return out

    def get(self, include_tabs=True):
        doc = {'documentId': self.data['documentId'], 'title': self.data['title'],
               'revisionId': self.revision_id()}
        if not include_tabs:
            doc.update(self._tab_content(self.data['tabs'][0]))
            return doc
        tops, by_id = [], {}
        for index, tab in enumerate(self.data['tabs']):
            node = {'tabProperties': {'tabId': tab['tabId'], 'title': tab['title'],
                                      'index': index},
                    'documentTab': self._tab_content(tab)}
            by_id[tab['tabId']] = node
            parent = tab.get('parent')
            if parent:
                by_id[parent].setdefault('childTabs', []).append(node)
            else:
                tops.append(node)
        doc['tabs'] = tops
        return doc

    # -- write -------------------------------------------------------------

    def batch_update(self, requests, write_control=None):
        control = write_control or {}
        required = control.get('requiredRevisionId')
        target = control.get('targetRevisionId')
        if required and required != self.revision_id():
            raise EmuError(400, "The required revision ID '%s' does not match the latest "
                                'revision.' % required)
        shifts = []
        if target and target != self.revision_id():
            known = [h for h in self.data['history']]
            start = next((n for n, h in enumerate(known) if h['from'] == target), None)
            if start is None:
                raise EmuError(400, "The target revision ID '%s' is not available." % target)
            shifts = [op for h in known[start:] for op in h['ops']]
        backup = copy.deepcopy(self.data)
        self.log = []
        replies = []
        try:
            for n, request in enumerate(requests):
                (kind, body), = request.items()
                if shifts:
                    body = _transform(body, shifts, self.data['tabs'][0]['tabId'])
                try:
                    replies.append(getattr(self, '_req_' + kind)(body) or {})
                except AttributeError:
                    raise EmuError(400, 'Invalid requests[%d]: unknown request %s' % (n, kind))
                except EmuError as exc:
                    raise EmuError(exc.status, 'Invalid requests[%d].%s: %s'
                                   % (n, kind, exc.message))
        except Exception:
            self.data.clear()
            self.data.update(backup)
            raise
        before = self.revision_id()
        self.data['rev'] += 1
        self.data['history'] = (self.data['history'] + [{'from': before, 'ops': self.log}])[-50:]
        return {'documentId': self.data['documentId'], 'replies': replies,
                'writeControl': {'requiredRevisionId': self.revision_id()}}

    def _locate(self, location):
        tab = self.tab(location.get('tabId'))
        return tab, Tabbed(tab).segment(location.get('segmentId'))

    def _location(self, body):
        if 'endOfSegmentLocation' in body:
            loc = body['endOfSegmentLocation']
            tab, items = self._locate(loc)
            return tab, items, loc, len(items) - 1
        loc = body['location']
        tab, items = self._locate(loc)
        return tab, items, loc, loc.get('index', 0)

    def _range(self, body):
        rng = body['range']
        tab, items = self._locate(rng)
        start, end = rng.get('startIndex', 0), rng.get('endIndex', 0)
        if not 0 <= start < end <= len(items):
            raise EmuError(400, 'Index %d to %d is outside the segment (0 to %d).'
                           % (start, end, len(items)))
        return tab, items, rng, start, end

    def _note(self, op, loc, *values):
        tab_id = loc.get('tabId') or self.data['tabs'][0]['tabId']
        self.log.append([op, tab_id, loc.get('segmentId') or ''] + list(values))

    def _check_para_index(self, items, i):
        if not (0 <= i < len(items)) or items[i][0] not in ('c', 'o', 'n'):
            raise EmuError(400, 'Index %d must be inside the bounds of an existing paragraph.' % i)
        if _is_low(items[i]):
            raise EmuError(400, 'Index %d is inside a surrogate pair.' % i)

    def _insert(self, items, loc, i, text):
        self._check_para_index(items, i)
        text = _clean(text.replace('\r', ''))
        if not text:
            return
        prev = items[i - 1] if i else None
        if prev is not None and prev[0] in ('c', 'o'):
            style = prev[2]
        else:
            style = items[i][1] if items[i][0] == 'n' else items[i][2]
        j = i
        while items[j][0] != 'n':
            j += 1
        newline = items[j]
        new = []
        for u in _units(text):
            if u == '\n':
                new.append(['n', dict(style), dict(newline[2]),
                            dict(newline[3]) if newline[3] is not None else None])
            else:
                new.append(['c', u, dict(style)])
        items[i:i] = new
        self._note('ins', loc, i, len(new))

    def _req_insertText(self, body):
        _, items, loc, i = self._location(body)
        self._insert(items, loc, i, body.get('text', ''))

    def _req_deleteContentRange(self, body):
        _, items, rng, start, end = self._range(body)
        if _is_low(items[start]) or (end < len(items) and _is_low(items[end])):
            raise EmuError(400, 'The range splits a surrogate pair.')
        for t_start, t_end in tables(items):
            if end <= t_start or start >= t_end:
                continue
            if start <= t_start and end >= t_end:
                continue
            inside = any(c[0] + 1 <= start and end <= c[1]
                         for r in table_rows(items, t_start)[0] for c in r['cells'])
            if not inside:
                raise EmuError(400, 'The range deletes part of a table.')
        for i in range(start, end):
            kind = items[i][0]
            if kind == 'sb':
                raise EmuError(400, 'The section break cannot be deleted.')
            if kind != 'n':
                continue
            following = items[i + 1][0] if i + 1 < len(items) else None
            whole_cell = False
            if following in (None, 'C', 'R', 'E'):
                # allowed only when the whole table around it goes away
                whole_cell = any(start <= a and end >= b and a <= i < b
                                 for a, b in tables(items))
                if not whole_cell:
                    raise EmuError(400, 'The last newline of a segment or cell cannot be deleted.')
            if following == 'T' and end <= i + 1:
                raise EmuError(400, 'The newline before a table cannot be deleted.')
        survivors = items[:start] + items[end:]
        for n, it in enumerate(survivors):
            if it[0] == 'T' and (n == 0 or survivors[n - 1][0] not in ('n', 'sb')):
                raise EmuError(400, 'A table must start after a newline.')
        items[:] = survivors
        self._note('del', rng, start, end)

    def _req_updateTextStyle(self, body):
        _, items, _, start, end = self._range(body)
        style = body.get('textStyle', {})
        fields = [f.strip() for f in body.get('fields', '').split(',') if f.strip()]
        if not fields:
            raise EmuError(400, 'fields is required.')
        slot = {'c': 2, 'o': 2, 'n': 1}
        for i in range(start, end):
            it = items[i]
            if it[0] not in slot:
                continue
            k = slot[it[0]]
            new = {} if '*' in fields else dict(it[k])
            for f in (list(style) if '*' in fields else fields):
                if f in style:
                    new[f] = copy.deepcopy(style[f])
                else:
                    new.pop(f, None)
            changed = list(it)
            changed[k] = new
            if it[0] == 'o':
                value = copy.deepcopy(it[1])
                next(iter(value.values()))['textStyle'] = copy.deepcopy(new)
                changed[1] = value
            items[i] = changed

    def _paragraphs(self, items, start, end):
        """(first_index, newline_index) of paragraphs overlapping the range."""
        out, first = [], None
        for i, it in enumerate(items):
            if it[0] in ('c', 'o', 'n', 'x'):
                if first is None:
                    first = i
                if it[0] == 'n':
                    if first < end and i >= start:
                        out.append((first, i))
                    first = None
            else:
                first = None
        return out

    def _req_updateParagraphStyle(self, body):
        _, items, _, start, end = self._range(body)
        style = body.get('paragraphStyle', {})
        fields = [f.strip() for f in body.get('fields', '').split(',') if f.strip()]
        if not fields:
            raise EmuError(400, 'fields is required.')
        for _, i in self._paragraphs(items, start, end):
            new = dict(items[i][2])
            for f in fields:
                if f == 'headingId':
                    raise EmuError(400, 'headingId is read only.')
                if f in style:
                    new[f] = copy.deepcopy(style[f])
                else:
                    new.pop(f, None)
            new.setdefault('namedStyleType', 'NORMAL_TEXT')
            if new['namedStyleType'].startswith(('HEADING', 'TITLE')):
                new.setdefault('headingId', self.new_id('h'))
            else:
                new.pop('headingId', None)
            items[i] = ['n', items[i][1], new, items[i][3]]

    def _req_createParagraphBullets(self, body):
        tab, items, rng, start, end = self._range(body)
        preset = body.get('bulletPreset', '')
        kind = ('number' if preset.startswith('NUMBERED') else
                'checkbox' if preset == 'BULLET_CHECKBOX' else 'bullet')
        lists = tab.setdefault('lists', {})
        paras = self._paragraphs(items, start, end)
        if not paras:
            return
        list_id = None
        first = paras[0][0]
        if first and items[first - 1][0] == 'n' and items[first - 1][3]:
            previous = items[first - 1][3]['listId']
            glyph = lists.get(previous, {}).get('listProperties', {}).get('nestingLevels', [{}])[0]
            if glyph == LIST_GLYPHS[kind]:
                list_id = previous
        if not list_id:
            list_id = self.new_id('kix')
            lists[list_id] = {'listProperties': {'nestingLevels': [LIST_GLYPHS[kind]] * 9}}
        for a, b in reversed(paras):
            level = 0
            while a + level < b and items[a + level][0] == 'c' and items[a + level][1] == '\t':
                level += 1
            bullet = {'listId': list_id}
            if level:
                bullet['nestingLevel'] = min(level, 8)
            items[b] = ['n', items[b][1], items[b][2], bullet]
            if level:
                del items[a:a + level]
                self._note('del', rng, a, a + level)

    def _req_deleteParagraphBullets(self, body):
        _, items, _, start, end = self._range(body)
        for _, i in self._paragraphs(items, start, end):
            items[i] = ['n', items[i][1], items[i][2], None]

    def _req_insertTable(self, body):
        tab, items, loc, i = self._location(body)
        rows, cols = body.get('rows', 0), body.get('columns', 0)
        if rows < 1 or cols < 1:
            raise EmuError(400, 'A table needs at least one row and one column.')
        if loc.get('segmentId') and tab['segments'][loc['segmentId']]['kind'] == 'footnote':
            raise EmuError(400, 'Tables cannot be inserted in footnotes.')
        self._insert(items, loc, i, '\n')
        new = [['T', cols]]
        for _ in range(rows):
            new.append(['R'])
            for _ in range(cols):
                new.extend([['C', {}], ['n', {}, {'namedStyleType': 'NORMAL_TEXT'}, None]])
        new.append(['E'])
        items[i + 1:i + 1] = new
        self._note('ins', loc, i + 1, len(new))

    def _table(self, body):
        where = body['tableCellLocation']
        loc = where['tableStartLocation']
        _, items = self._locate(loc)
        start = loc.get('index', 0)
        if not (0 <= start < len(items)) or items[start][0] != 'T':
            raise EmuError(400, 'There is no table starting at index %d.' % start)
        rows, end = table_rows(items, start)
        r, c = where.get('rowIndex', 0), where.get('columnIndex', 0)
        if not 0 <= r < len(rows) or not 0 <= c < len(rows[r]['cells']):
            raise EmuError(400, 'The cell (%d, %d) is outside the table.' % (r, c))
        return items, loc, start, end, rows, r, c

    def _empty_cell(self, items, cell):
        ref = items[cell[1] - 1]
        style = dict(ref[2])
        style.pop('headingId', None)
        return [['C', dict(items[cell[0]][1])],
                ['n', dict(ref[1]), style, dict(ref[3]) if ref[3] is not None else None]]

    def _req_insertTableRow(self, body):
        items, loc, _, _, rows, r, _ = self._table(body)
        row = rows[r]
        at = row['end'] if body.get('insertBelow') else row['start']
        new = [['R']]
        for cell in row['cells']:
            new.extend(self._empty_cell(items, cell))
        items[at:at] = new
        self._note('ins', loc, at, len(new))

    def _req_deleteTableRow(self, body):
        items, loc, start, end, rows, r, _ = self._table(body)
        a, b = (start, end) if len(rows) == 1 else (rows[r]['start'], rows[r]['end'])
        del items[a:b]
        self._note('del', loc, a, b)

    def _req_insertTableColumn(self, body):
        items, loc, start, _, rows, _, c = self._table(body)
        items[start] = ['T', items[start][1] + 1]
        for row in reversed(rows):
            cell = row['cells'][c]
            at = cell[1] if body.get('insertRight') else cell[0]
            new = self._empty_cell(items, cell)
            items[at:at] = new
            self._note('ins', loc, at, len(new))

    def _req_deleteTableColumn(self, body):
        items, loc, start, end, rows, _, c = self._table(body)
        if len(rows[0]['cells']) == 1:
            del items[start:end]
            self._note('del', loc, start, end)
            return
        items[start] = ['T', items[start][1] - 1]
        for row in reversed(rows):
            a, b = row['cells'][c]
            del items[a:b]
            self._note('del', loc, a, b)

    def _req_insertInlineImage(self, body):
        tab, items, loc, i = self._location(body)
        uri = body.get('uri', '')
        if not uri.startswith(('http://', 'https://')):
            raise EmuError(400, 'The image URL must be publicly reachable over http or https.')
        self._check_para_index(items, i)
        object_id = self.new_id('kix')
        tab.setdefault('inlineObjects', {})[object_id] = {
            'inlineObjectProperties': {'embeddedObject': {
                'imageProperties': {'sourceUri': uri},
                'size': body.get('objectSize', {})}}}
        items[i:i] = [['o', {'inlineObjectElement': {'inlineObjectId': object_id,
                                                     'textStyle': {}}}, {}]]
        self._note('ins', loc, i, 1)
        return {'insertInlineImage': {'objectId': object_id}}

    def _req_replaceAllText(self, body):
        want = body['containsText']['text']
        case = body['containsText'].get('matchCase', False)
        new = body.get('replaceText', '')
        only = body.get('tabsCriteria', {}).get('tabIds')
        needle = list(_units(want if case else want.lower()))
        changed = 0
        for tab in self.data['tabs']:
            if only and tab['tabId'] not in only:
                continue
            for seg_id, seg in tab['segments'].items():
                items = seg['items']
                loc = {'tabId': tab['tabId'], 'segmentId': seg_id}
                i = len(items) - len(needle)
                while i >= 0:
                    part = items[i:i + len(needle)]
                    if all(p[0] == 'c' and (p[1] if case else p[1].lower()) == n
                           for p, n in zip(part, needle)):
                        style = part[0][2]
                        items[i:i + len(needle)] = [['c', u, dict(style)] for u in _units(new)]
                        self._note('del', loc, i, i + len(needle))
                        self._note('ins', loc, i, u16(new))
                        changed += 1
                        i -= len(needle)
                    else:
                        i -= 1
        return {'replaceAllText': {'occurrencesChanged': changed}}


def _transform(body, ops, first_tab):
    """Move the indexes of a request past edits made after its target revision."""
    body = copy.deepcopy(body)

    def move(index, tab_id, seg_id):
        for op in ops:
            if op[1] != (tab_id or first_tab) or op[2] != (seg_id or ''):
                continue
            if op[0] == 'ins':
                if op[3] <= index:
                    index += op[4]
            else:
                a, b = op[3], op[4]
                if index >= b:
                    index -= b - a
                elif index > a:
                    index = a
        return index

    def walk(d):
        if not isinstance(d, dict):
            return
        for key in ('index', 'startIndex', 'endIndex'):
            if key in d:
                d[key] = move(d[key], d.get('tabId'), d.get('segmentId'))
        for value in d.values():
            walk(value)

    walk(body)
    return body


class Service(object):
    """Documents by id, optionally saved to a folder.

    `before_write` holds callables that run once each, between a client's read
    and its write. That is how tests play "someone else is typing".
    """

    def __init__(self, folder=None):
        self.folder = folder
        self.docs = {}
        self.before_write = []
        self.calls = []

    def add(self, data):
        doc = EmuDoc(data)
        self.docs[data['documentId']] = doc
        self.save(doc)
        return doc

    def path(self, doc_id):
        return os.path.join(self.folder, 'emulated-%s.json' % doc_id)

    def doc(self, doc_id):
        if doc_id not in self.docs:
            if self.folder and os.path.exists(self.path(doc_id)):
                with open(self.path(doc_id), encoding='utf-8') as f:
                    self.docs[doc_id] = EmuDoc(json.load(f))
            else:
                raise EmuError(404, 'Requested entity was not found.')
        return self.docs[doc_id]

    def save(self, doc):
        if not self.folder:
            return
        os.makedirs(self.folder, exist_ok=True)
        path = self.path(doc.data['documentId'])
        with open(path + '.tmp', 'w', encoding='utf-8', newline='\n') as f:
            json.dump(doc.data, f)
        os.replace(path + '.tmp', path)

    def get(self, doc_id, include_tabs=True):
        self.calls.append('get')
        return self.doc(doc_id).get(include_tabs)

    def batch_update(self, doc_id, requests, write_control=None):
        self.calls.append('batchUpdate')
        doc = self.doc(doc_id)
        if self.before_write:
            self.before_write.pop(0)(doc)
            self.save(doc)
        reply = doc.batch_update(requests, write_control)
        self.save(doc)
        return reply

    def documents(self):
        """The shape of googleapiclient, which version 1 of this tool used."""
        return _Documents(self)


class _Call(object):
    def __init__(self, fn):
        self.execute = fn


class _Documents(object):
    def __init__(self, service):
        self.service = service

    def get(self, documentId, includeTabsContent=False, **_):
        return _Call(lambda: self.service.get(documentId, includeTabsContent))

    def batchUpdate(self, documentId, body):
        return _Call(lambda: self.service.batch_update(
            documentId, body['requests'], body.get('writeControl')))


# -- building documents -------------------------------------------------------

def para(text='', named='NORMAL_TEXT', bullet=None, extra=None):
    """Items of one paragraph. `text` is a string or [(string or element, style)]."""
    runs = [(text, {})] if isinstance(text, str) else text
    items = []
    for value, style in runs:
        if isinstance(value, dict):
            payload = copy.deepcopy(value)
            next(iter(payload.values()))['textStyle'] = style
            items.append(['o', payload, style])
        else:
            items.extend(['c', u, style] for u in _units(value))
    pstyle = {'namedStyleType': named}
    if named != 'NORMAL_TEXT' and named != 'SUBTITLE':
        pstyle['headingId'] = 'h.%s' % hashlib.sha1(
            (str(text) + named).encode('utf-8', 'replace')).hexdigest()[:8]
    pstyle.update(extra or {})
    items.append(['n', {}, pstyle, bullet])
    return items


def table(rows):
    """Items of a table. A cell is a string, run list or list of paragraphs."""
    items = [['T', len(rows[0])]]
    for row in rows:
        items.append(['R'])
        for cell in row:
            items.append(['C', {}])
            if isinstance(cell, str):
                items.extend(para(cell))
            elif cell and isinstance(cell[0], tuple):
                items.extend(para(cell))
            else:
                for p in cell:
                    items.extend(p)
    items.append(['E'])
    return items


def body(*blocks):
    items = [['sb']]
    for b in blocks:
        items.extend(b)
    return items


def make_tab(tab_id, title, items, headers=None, footers=None, footnotes=None, **extra):
    segments = {'': {'kind': 'body', 'items': items}}
    for kind, group in (('header', headers), ('footer', footers), ('footnote', footnotes)):
        for seg_id, value in (group or {}).items():
            segments[seg_id] = {'kind': kind, 'items': value}
    tab = {'tabId': tab_id, 'title': title, 'segments': segments, 'lists': {},
           'inlineObjects': {}}
    tab.update(extra)
    return tab


def from_api(raw):
    """An emulated document built from an API response."""
    tabs = []

    def add(node, parent):
        props = node.get('tabProperties', {})
        content = node.get('documentTab', {})
        segments = {'': {'kind': 'body',
                         'items': items_from_content(content.get('body', {}).get('content', []))}}
        for group, kind in (('headers', 'header'), ('footers', 'footer'),
                            ('footnotes', 'footnote')):
            for seg_id, value in content.get(group, {}).items():
                segments[seg_id] = {'kind': kind,
                                    'items': items_from_content(value.get('content', []))}
        tab = {'tabId': props.get('tabId', ''), 'title': props.get('title', ''),
               'segments': segments, 'lists': copy.deepcopy(content.get('lists', {})),
               'inlineObjects': copy.deepcopy(content.get('inlineObjects', {}))}
        if parent:
            tab['parent'] = parent
        tabs.append(tab)
        for child in node.get('childTabs', []):
            add(child, tab['tabId'])

    for node in raw.get('tabs') or [{'documentTab': raw}]:
        add(node, None)
    return EmuDoc({'documentId': raw.get('documentId', ''), 'title': raw.get('title', ''),
                   'tabs': tabs, 'next_id': 100000})


def sample(doc_id='demo'):
    """The demo document: a product spec with three tabs."""
    bold, italic = {'bold': True}, {'italic': True}
    link = {'link': {'url': 'https://example.com/refund-policy'}, 'underline': True}
    chip = {'person': {'personId': 'p1', 'personProperties': {
        'name': 'Dana Reed', 'email': 'dana@example.com'}}}
    image = {'inlineObjectElement': {'inlineObjectId': 'kix.img1'}}
    note = {'footnoteReference': {'footnoteId': 'kix.fn1', 'footnoteNumber': '1'}}
    bl = {'listId': 'kix.b1'}
    spec = body(
        para('Refunds for Lumen Shop', 'TITLE'),
        para('Summary', 'HEADING_1'),
        para([('Shoppers can ask for a ', {}), ('refund', bold),
              (' from the order page. The rules follow the ', {}),
              ('refund policy', link), ('.', {}), (note, {})]),
        para([('Owner: ', bold), (chip, {}), (' \U0001f3af Target: refunds in under 3 days.', {})]),
        para('Timeline', 'HEADING_1'),
        para([('Public launch is planned for ', {}), ('5 March', bold),
              (' \U0001f680 after a two week pilot.', {})]),
        table([['Milestone', 'Date', 'Owner'],
               ['Design review', '12 February', 'Sam'],
               ['Pilot', '19 February', 'Dina'],
               ['Public launch', '5 March', 'Sam']]),
        para(),
        para('Scope', 'HEADING_2'),
        para('Card payments', bullet=dict(bl)),
        para('Wallet balance', bullet=dict(bl)),
        para([('Cash on delivery is ', {}), ('not', italic), (' covered.', {})], bullet=dict(bl)),
        para('Flow', 'HEADING_2'),
        para([(image, {})]),
        para('The shopper picks items, gives a reason and gets a reference number.'),
        para('Risks', 'HEADING_1'),
        table([['Risk', 'Owner', 'Status'],
               ['Payments', 'Dina', 'Open'],
               ['Fraud checks', 'Sam', 'Open'],
               ['Support load', 'Lee', 'Watching']]),
        para(),
        para('Revision history', 'HEADING_1'),
        table([['Version', 'Date', 'Change'],
               ['v1.0', '2 February', 'First draft'],
               ['v1.1', '9 February', 'Added the pilot']]),
        para(),
    )
    rollout = body(
        para('Rollout plan', 'HEADING_1'),
        para('Week one: 5 percent of shoppers. Week two: everyone, if the pilot holds.'),
        para('Support', 'HEADING_2'),
        para('Support gets a short guide before the public launch on 5 March.'),
    )
    notes = body(
        para('Open questions', 'HEADING_1'),
        para('Do we refund the delivery fee \u201cas is\u201d or in part?'),
        para(),
    )
    main = make_tab('t.0', 'Spec', spec,
                    headers={'kix.hdr': para('Lumen Shop, draft for review')},
                    footers={'kix.ftr': para('Internal')},
                    footnotes={'kix.fn1': para(' Version of 2 February.')})
    main['lists'] = {'kix.b1': {'listProperties': {
        'nestingLevels': [LIST_GLYPHS['bullet']] * 9}}}
    main['inlineObjects'] = {'kix.img1': {'inlineObjectProperties': {'embeddedObject': {
        'imageProperties': {'sourceUri': 'https://example.com/flow.png'}}}}}
    comments = [
        {'id': 'c1', 'content': 'Check with finance before we move this date.',
         'author': {'displayName': 'Dina'}, 'quotedFileContent': {'value': '5 March'},
         'resolved': False, 'replies': []},
    ]
    return {'documentId': doc_id, 'title': 'PRD: Refunds (demo)', 'comments': comments,
            'tabs': [main, make_tab('t.rollout', 'Rollout', rollout),
                     make_tab('t.notes', 'Notes', notes, parent='t.rollout')]}
