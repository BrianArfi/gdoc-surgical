# python-ok: public skill, runs on strangers' machines with no build step; plugin directories reject binaries
"""One correct view of a Google Doc.

Every paragraph is a list of characters with their real document index. A
non-text element (image, smart chip, footnote mark, page break) is one U+FFFC
placeholder, so it keeps its place. Indexes are Google's UTF-16 indexes and are
never computed with len().
"""
import re

from . import AMBIGUOUS, ERROR, NOT_FOUND, GdocError, short

OBJ = '\ufffc'
HEADING_LEVELS = {'TITLE': 0, 'HEADING_1': 1, 'HEADING_2': 2, 'HEADING_3': 3,
                  'HEADING_4': 4, 'HEADING_5': 5, 'HEADING_6': 6}
NUMBER_GLYPHS = ('DECIMAL', 'ZERO_DECIMAL', 'ALPHA', 'UPPER_ALPHA', 'ROMAN',
                 'UPPER_ROMAN')

# Quotes, dashes and spaces that look alike. One character maps to one
# character, so offsets stay valid.
_LOOSE = str.maketrans({
    '\u2018': "'", '\u2019': "'", '\u201a': "'", '\u2032': "'",
    '\u201c': '"', '\u201d': '"', '\u201e': '"', '\u2033': '"',
    '\u00a0': ' ', '\u2007': ' ', '\u202f': ' ', '\u2009': ' ',
    '\u2011': '-', '\u2013': '-', '\u2014': '-',
})


def loose(text):
    return text.translate(_LOOSE)


def fold(text, match_case=False):
    """Loose form used for matching. Same length as the input."""
    text = loose(text)
    if match_case:
        return text
    low = text.lower()
    if len(low) == len(text):
        return low
    return ''.join(c.lower() if len(c.lower()) == 1 else c for c in text)


class Para(object):
    __slots__ = ('seg', 'start', 'end', 'text', 'pos', 'objs', 'runs', 'pstyle',
                 'bullet', 'list_kind', 'level', 'cell', 'top')

    @property
    def named(self):
        return self.pstyle.get('namedStyleType', 'NORMAL_TEXT')

    @property
    def heading(self):
        return HEADING_LEVELS.get(self.named)

    @property
    def body_text(self):
        return self.text[:-1] if self.text.endswith('\n') else self.text

    def shown(self):
        """Text with objects written as their labels."""
        return ''.join('{%s}' % self.objs[i][1] if i in self.objs else c
                       for i, c in enumerate(self.body_text))

    def words(self):
        return len(self.body_text.replace(OBJ, ' ').split())

    def style_at(self, offset):
        for a, b, style, _ in self.runs:
            if a <= offset < b:
                return style
        return {}


class Cell(object):
    def __init__(self, start, end, blocks, style):
        self.start, self.end, self.blocks, self.style = start, end, blocks, style

    @property
    def paras(self):
        return [b for b in self.blocks if isinstance(b, Para)]

    @property
    def text(self):
        return '\n'.join(p.body_text for p in self.paras).strip()


class Row(object):
    def __init__(self, start, end, cells):
        self.start, self.end, self.cells = start, end, cells

    @property
    def texts(self):
        return [c.text for c in self.cells]


class Table(object):
    def __init__(self, seg, start, end, rows, columns):
        self.seg, self.start, self.end = seg, start, end
        self.rows, self.columns = rows, columns
        self.number = None
        self.top = None

    @property
    def header(self):
        return self.rows[0].texts if self.rows else []

    def merged(self):
        return any(c.style.get('rowSpan', 1) > 1 or c.style.get('columnSpan', 1) > 1
                   for r in self.rows for c in r.cells)


class Other(object):
    """Table of contents and anything else that is never edited."""

    def __init__(self, start, end, kind):
        self.start, self.end, self.kind = start, end, kind
        self.top = None


class Flow(object):
    """Consecutive paragraphs with nothing structural between them. A match and
    an edit stay inside one flow."""

    def __init__(self, seg, paras):
        self.seg = seg
        self.paras = paras
        self.text = ''.join(p.text for p in paras)
        self.offsets = []
        n = 0
        for p in paras:
            self.offsets.append(n)
            n += len(p.text)
        self._pos = None

    @property
    def pos(self):
        if self._pos is None:
            out = []
            for p in self.paras:
                out.extend(p.pos)
            self._pos = out
        return self._pos

    def index(self, offset):
        pos = self.pos
        return pos[offset] if offset < len(pos) else self.paras[-1].end

    def para_at(self, offset):
        lo, hi = 0, len(self.offsets) - 1
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if self.offsets[mid] <= offset:
                lo = mid
            else:
                hi = mid - 1
        return self.paras[lo], offset - self.offsets[lo], lo


class Segment(object):
    def __init__(self, tab, seg_id, kind):
        self.tab, self.id, self.kind = tab, seg_id, kind
        self.blocks = []
        self._flows = None

    @property
    def key(self):
        return (self.tab.id, self.id)

    def location(self, index):
        loc = {'index': index}
        if self.id:
            loc['segmentId'] = self.id
        if self.tab.id:
            loc['tabId'] = self.tab.id
        return loc

    def range(self, start, end):
        rng = {'startIndex': start, 'endIndex': end}
        if self.id:
            rng['segmentId'] = self.id
        if self.tab.id:
            rng['tabId'] = self.tab.id
        return rng

    @property
    def flows(self):
        if self._flows is None:
            out = []

            def walk(blocks):
                run = []
                for b in blocks:
                    if isinstance(b, Para):
                        run.append(b)
                        continue
                    if run:
                        out.append(Flow(self, run))
                        run = []
                    if isinstance(b, Table):
                        for row in b.rows:
                            for cell in row.cells:
                                walk(cell.blocks)
                if run:
                    out.append(Flow(self, run))

            walk(self.blocks)
            self._flows = out
        return self._flows

    def paragraphs(self):
        for flow in self.flows:
            for p in flow.paras:
                yield p


class Tab(object):
    def __init__(self, tab_id, title, depth):
        self.id, self.title, self.depth = tab_id, title, depth
        self.segments = []
        self.lists = {}
        self.inline_objects = {}

    @property
    def body(self):
        return self.segments[0]


class Doc(object):
    def __init__(self, raw):
        self.raw = raw
        self.id = raw.get('documentId', '')
        self.title = raw.get('title', '')
        self.revision = raw.get('revisionId')
        self.tabs = []
        self.tables = []
        self.images = 0
        self._suggestions = 0
        if raw.get('tabs'):
            self._walk_tabs(raw['tabs'], 0)
        else:
            self._add_tab('', self.title, 0, raw)
        self._number_tables()

    # -- parsing -----------------------------------------------------------

    def _walk_tabs(self, tabs, depth):
        for t in tabs:
            props = t.get('tabProperties', {})
            self._add_tab(props.get('tabId', ''), props.get('title', ''), depth,
                          t.get('documentTab', {}))
            self._walk_tabs(t.get('childTabs', []), depth + 1)

    def _add_tab(self, tab_id, title, depth, content):
        tab = Tab(tab_id, title, depth)
        tab.lists = content.get('lists', {})
        tab.inline_objects = content.get('inlineObjects', {})
        self.tabs.append(tab)
        body = Segment(tab, '', 'body')
        body.blocks = self._blocks(body, content.get('body', {}).get('content', []), None)
        tab.segments.append(body)
        for group, kind in (('headers', 'header'), ('footers', 'footer'),
                            ('footnotes', 'footnote')):
            for seg_id, value in content.get(group, {}).items():
                seg = Segment(tab, seg_id, kind)
                seg.blocks = self._blocks(seg, value.get('content', []), None)
                tab.segments.append(seg)

    def _blocks(self, seg, content, cell):
        out = []
        for el in content:
            start, end = el.get('startIndex', 0), el.get('endIndex', 0)
            if 'paragraph' in el:
                block = self._para(seg, el, cell)
            elif 'table' in el:
                t = el['table']
                table = Table(seg, start, end, [], t.get('columns', 0))
                for r_i, row in enumerate(t.get('tableRows', [])):
                    cells = []
                    for c_i, c in enumerate(row.get('tableCells', [])):
                        cells.append(Cell(
                            c.get('startIndex', 0), c.get('endIndex', 0),
                            self._blocks(seg, c.get('content', []), (table, r_i, c_i)),
                            c.get('tableCellStyle', {})))
                    table.rows.append(Row(row.get('startIndex', 0),
                                          row.get('endIndex', 0), cells))
                block = table
            elif 'sectionBreak' in el:
                continue
            else:
                block = Other(start, end,
                              'toc' if 'tableOfContents' in el else 'other')
            if cell is None:
                block.top = len(out)
            out.append(block)
        return out

    def _para(self, seg, el, cell):
        data = el['paragraph']
        p = Para()
        p.seg = seg
        p.start = el.get('startIndex', 0)
        p.end = el.get('endIndex', 0)
        p.cell = cell
        p.top = None
        p.pstyle = data.get('paragraphStyle', {})
        p.bullet = data.get('bullet')
        p.list_kind = None
        p.level = 0
        if p.bullet is not None:
            p.level = p.bullet.get('nestingLevel', 0)
            p.list_kind = list_kind(seg.tab.lists.get(p.bullet.get('listId'), {}), p.level)
        parts, pos, objs, runs = [], [], {}, []
        offset = 0
        for e in data.get('elements', []):
            s = e.get('startIndex', 0)
            run = e.get('textRun')
            if run is not None:
                text = run.get('content', '')
                style = run.get('textStyle', {})
                suggested = bool(run.get('suggestedInsertionIds')
                                 or run.get('suggestedDeletionIds'))
                if not text or max(text) <= '\uffff':
                    pos.extend(range(s, s + len(text)))
                else:
                    for ch in text:
                        pos.append(s)
                        s += 2 if ch > '\uffff' else 1
                parts.append(text)
            else:
                text = OBJ
                kind = next((k for k in e if k not in ('startIndex', 'endIndex')), 'object')
                payload = e.get(kind) or {}
                style = payload.get('textStyle', {})
                suggested = bool(payload.get('suggestedInsertionIds')
                                 or payload.get('suggestedDeletionIds'))
                objs[offset] = (kind, self._label(kind, payload), payload)
                pos.append(s)
                parts.append(OBJ)
            runs.append((offset, offset + len(text), style, suggested))
            offset += len(text)
        p.text = ''.join(parts)
        p.pos = pos
        p.objs = objs
        p.runs = runs
        if not p.pos:
            p.pos = [p.start]
            p.text = '\n'
        return p

    def _label(self, kind, payload):
        if kind == 'inlineObjectElement':
            self.images += 1
            return 'image %d' % self.images
        if kind == 'person':
            props = payload.get('personProperties', {})
            return 'person: %s' % clean_label(props.get('name') or props.get('email') or '?')
        if kind == 'richLink':
            props = payload.get('richLinkProperties', {})
            return 'chip: %s' % clean_label(props.get('title') or props.get('uri') or '?')
        if kind == 'footnoteReference':
            return 'footnote %s' % payload.get('footnoteNumber', '?')
        return {'pageBreak': 'page-break', 'columnBreak': 'column-break',
                'horizontalRule': 'rule', 'equation': 'equation',
                'autoText': 'auto', 'dateElement': 'date'}.get(kind, 'object')

    def _number_tables(self):
        ordered = [t.body for t in self.tabs]
        ordered += [s for t in self.tabs for s in t.segments[1:]]
        for seg in ordered:
            for b in seg.blocks:
                if isinstance(b, Table):
                    b.number = len(self.tables)
                    self.tables.append(b)

    # -- lookup ------------------------------------------------------------

    def segments(self, tab=None):
        for t in self.tabs:
            if tab is None or t is tab:
                for s in t.segments:
                    yield s

    def paragraphs(self, tab=None):
        for s in self.segments(tab):
            for p in s.paragraphs():
                yield p

    def tab(self, name):
        """A tab by id, title or 1-based number. None when name is empty."""
        if name in (None, ''):
            return None
        name = str(name)
        for t in self.tabs:
            if t.id == name:
                return t
        hits = ([t for t in self.tabs if fold(t.title) == fold(name)]
                or [t for t in self.tabs if fold(name) in fold(t.title)])
        if not hits and name.isdigit() and 0 < int(name) <= len(self.tabs):
            hits = [self.tabs[int(name) - 1]]
        if len(hits) == 1:
            return hits[0]
        titles = ', '.join('"%s"' % t.title for t in (hits or self.tabs))
        raise GdocError('Tab "%s" %s. Tabs: %s' % (
            name, 'is not unique' if hits else 'not found', titles),
            AMBIGUOUS if hits else NOT_FOUND)


def clean_label(text):
    return re.sub(r'[{}\n|]', ' ', str(text)).strip()


def list_kind(lst, level):
    levels = lst.get('listProperties', {}).get('nestingLevels', [])
    info = levels[level] if level < len(levels) else {}
    if info.get('glyphSymbol'):
        return 'bullet'
    if info.get('glyphType') in NUMBER_GLYPHS:
        return 'number'
    if info.get('glyphType') in ('GLYPH_TYPE_UNSPECIFIED', 'NONE'):
        return 'checkbox'
    return 'bullet'


# -- sections ----------------------------------------------------------------

def headings(seg):
    return [b for b in seg.blocks
            if isinstance(b, Para) and b.heading is not None and b.body_text.strip()]


def section_end(seg, head):
    """Index (exclusive) of the last top-level block of the section of `head`."""
    for b in seg.blocks[head.top + 1:]:
        if isinstance(b, Para) and b.heading is not None and b.heading <= head.heading \
                and b.body_text.strip():
            return b.top
    return len(seg.blocks)


def section_path(seg, top):
    """Headings above top-level block `top`, outermost first."""
    path = []
    for h in headings(seg):
        if h.top > top:
            break
        while path and path[-1].heading >= h.heading:
            path.pop()
        path.append(h)
    return path


def find_section(doc, name, tab=None):
    """The heading paragraph called `name`. "A > B" picks B under A."""
    wanted = [fold(x.strip()) for x in str(name).split('>') if x.strip()]
    if not wanted:
        raise GdocError('--section needs a heading text', NOT_FOUND)
    all_heads = []
    for seg in doc.segments(tab):
        for h in headings(seg):
            path = [fold(x.shown().strip()) for x in section_path(seg, h.top)]
            all_heads.append((h, path))

    def parents_ok(path):
        rest = list(path[:-1])
        return all(any(w in p for p in rest) for w in wanted[:-1])

    for test in (lambda t: t == wanted[-1], lambda t: t.startswith(wanted[-1]),
                 lambda t: wanted[-1] in t):
        hits = [h for h, path in all_heads if test(path[-1]) and parents_ok(path)]
        if len(hits) == 1:
            return hits[0]
        if hits:
            raise GdocError(
                'Section "%s" matches %d headings: %s. Use "Parent > Heading" or --tab.'
                % (name, len(hits), ', '.join(
                    '"%s" (%s)' % (h.body_text, h.seg.tab.title) for h in hits[:5])),
                AMBIGUOUS)
    raise GdocError('No heading matches "%s". Run: gdoc.py outline DOC' % name, NOT_FOUND)


def top_block_of(para):
    return para.cell[0].top if para.cell else para.top


def place(doc, para):
    """Human readable place of a paragraph."""
    seg = para.seg
    parts = []
    if len(doc.tabs) > 1:
        parts.append(seg.tab.title)
    if seg.kind != 'body':
        parts.append(seg.kind)
    top = top_block_of(para)
    if top is not None:
        path = section_path(seg, top)
        if path:
            parts.append(short(path[-1].shown(), 40))
    if para.cell:
        table, r, c = para.cell
        if table.number is not None:
            parts.append('table %d' % table.number)
        first = table.rows[r].cells[0].text
        parts.append('row %d "%s"' % (r, short(first, 24)) if first else 'row %d' % r)
        head = table.header[c] if c < len(table.header) else ''
        parts.append(short(head, 24) if head and r else 'col %d' % c)
    return ' / '.join(parts) or 'body'


# -- tables, rows, columns ---------------------------------------------------

def _is_int(value):
    return isinstance(value, int) or bool(re.match(r'^-?\d+$', str(value).strip()))


def _pick(label, hits, describe):
    if len(hits) == 1:
        return hits[0]
    raise GdocError('%s matches %d: %s. Use the number.' % (
        label, len(hits), ', '.join(describe(h) for h in hits[:6])), AMBIGUOUS)


def find_table(doc, value, tab=None):
    """Table by number, header row text, or heading above it."""
    tables = [t for t in doc.tables if tab is None or t.seg.tab is tab]
    if value in (None, ''):
        value = 0
    if _is_int(value):
        n = int(value)
        for t in doc.tables:
            if t.number == n:
                return t
        raise GdocError('Table %d not found, the document has %d. Run: gdoc.py outline DOC'
                        % (n, len(doc.tables)), NOT_FOUND)
    name = fold(str(value).strip())

    def heading_of(t):
        path = section_path(t.seg, t.top)
        return path[-1].shown() if path else ''

    for test in (lambda t: any(fold(h) == name for h in t.header),
                 lambda t: fold(heading_of(t)) == name,
                 lambda t: any(name in fold(h) for h in t.header),
                 lambda t: name in fold(heading_of(t))):
        hits = [t for t in tables if test(t)]
        if hits:
            return _pick('--table "%s"' % value, hits,
                         lambda t: 'table %d [%s]' % (t.number, short(' | '.join(t.header), 40)))
    raise GdocError('No table matches "%s". Run: gdoc.py outline DOC' % value, NOT_FOUND)


def find_row(table, value):
    n_rows = len(table.rows)
    if _is_int(value):
        n = int(value)
        if n < 0:
            n += n_rows
        if 0 <= n < n_rows:
            return n
        raise GdocError('Row %s out of range, table %s has %d rows (0 to %d).'
                        % (value, table.number, n_rows, n_rows - 1), ERROR)
    name = fold(str(value).strip())
    firsts = [fold(r.cells[0].text) for r in table.rows]
    for test in (lambda t: t == name, lambda t: name in t):
        hits = [i for i, t in enumerate(firsts) if test(t)]
        if hits:
            return _pick('--row "%s"' % value, hits, lambda i: 'row %d' % i)
    raise GdocError('No row starts with "%s" in table %s. Run: gdoc.py read DOC --table %s'
                    % (value, table.number, table.number), NOT_FOUND)


def find_col(table, value):
    if _is_int(value):
        n = int(value)
        if n < 0:
            n += table.columns
        if 0 <= n < table.columns:
            return n
        raise GdocError('Column %s out of range, table %s has %d columns (0 to %d).'
                        % (value, table.number, table.columns, table.columns - 1), ERROR)
    name = fold(str(value).strip())
    heads = [fold(h) for h in table.header]
    for test in (lambda t: t == name, lambda t: name in t):
        hits = [i for i, t in enumerate(heads) if test(t)]
        if hits:
            return _pick('--col "%s"' % value, hits, lambda i: 'column %d' % i)
    raise GdocError('No column "%s" in table %s. Columns: %s'
                    % (value, table.number, ' | '.join(table.header)), NOT_FOUND)


# -- find --------------------------------------------------------------------

class Match(object):
    def __init__(self, flow, start, end):
        self.flow, self.start, self.end = flow, start, end

    @property
    def para(self):
        return self.flow.para_at(self.start)[0]

    @property
    def text(self):
        return self.flow.text[self.start:self.end]

    def context(self, size=40):
        t = self.flow.text
        a, b = max(0, self.start - size), min(len(t), self.end + size)
        out = '%s[%s]%s' % (t[a:self.start], t[self.start:self.end], t[self.end:b])
        out = out.replace(OBJ, '{obj}').replace('\n', ' / ').replace('\x0b', ' / ')
        return ('...' if a else '') + out.strip(' /') + ('...' if b < len(t) else '')


def scope_blocks(doc, tab=None, section=None):
    """(segment, paragraphs) pairs inside the scope."""
    if section:
        head = find_section(doc, section, tab)
        seg = head.seg
        end = section_end(seg, head)
        allowed = set()

        def add(blocks):
            for b in blocks:
                if isinstance(b, Para):
                    allowed.add(id(b))
                elif isinstance(b, Table):
                    for row in b.rows:
                        for cell in row.cells:
                            add(cell.blocks)

        add(seg.blocks[head.top:end])
        return [seg], allowed
    return list(doc.segments(tab)), None


def find(doc, needle, tab=None, section=None, match_case=False, regex=False):
    """All matches, in document order."""
    segments, allowed = scope_blocks(doc, tab, section)
    if not needle:
        raise GdocError('Nothing to find: the search text is empty.', NOT_FOUND)
    if regex:
        try:
            pattern = re.compile(needle, 0 if match_case else re.IGNORECASE)
        except re.error as exc:
            raise GdocError('Bad regular expression: %s' % exc, NOT_FOUND)
    else:
        needle = needle.replace('\r\n', '\n')
        pattern = re.compile(re.escape(fold(needle, match_case)))
    out = []
    for seg in segments:
        for flow in seg.flows:
            if allowed is not None and id(flow.paras[0]) not in allowed:
                continue
            hay = flow.text if regex else fold(flow.text, match_case)
            if not regex:
                # the last newline of a flow can never be edited
                hay = hay[:-1] if not needle.endswith('\n') else hay
            for m in pattern.finditer(hay):
                if m.end() > m.start():
                    out.append(Match(flow, m.start(), m.end()))
    return out


def closest(doc, needle, tab=None, limit=3):
    """The passages most like `needle`, for a search that found nothing."""
    import difflib
    want = fold(needle)
    words = set(want.split())
    scored = []
    for p in doc.paragraphs(tab):
        hay = fold(p.shown())
        if not hay.strip():
            continue
        sm = difflib.SequenceMatcher(None, want, hay, autojunk=False)
        if not words & set(hay.split()) and sm.quick_ratio() < 0.2:
            continue
        m = sm.find_longest_match(0, len(want), 0, len(hay))
        a = max(0, m.b - m.a)
        window = hay[a:a + len(want)]
        score = difflib.SequenceMatcher(None, want, window, autojunk=False).ratio()
        scored.append((score, -len(scored), p, a))
    scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
    out = []
    for score, _, p, a in scored[:limit]:
        if score < 0.3:
            break
        text = p.shown()
        out.append((p, short(text[max(0, a - 20):a + len(needle) + 40], 100)))
    return out
