# python-ok: public skill, runs on strangers' machines with no build step; plugin directories reject binaries
"""The small markdown dialect of gdoc-surgical, both directions.

One document paragraph is one line. A table is a pipe table. A thing that
markdown cannot hold (image paragraph, table of contents) is one comment line
`<!-- keep: ... -->`. An inline object is written `{{image 2}}` or
`{{person: Name}}`.

A parsed line is a "block":
    {'kind': 'p', 'named': 'NORMAL_TEXT', 'list': None or (kind, level),
     'text': str, 'runs': [(start, end, attrs)], 'objs': [labels]}
    {'kind': 'table', 'rows': [[cell, ...]]}   cell = (text, runs, objs)
    {'kind': 'keep', 'label': str}
    {'kind': 'comment', 'text': str}
"""
import re

from . import short
from .model import OBJ, Para, Table

MONO = 'Roboto Mono'
MONO_FONTS = ('roboto mono', 'courier new', 'consolas', 'source code pro', 'courier')
ATTRS = ('bold', 'italic', 'strike', 'code', 'link')
_MARK = {'bold': '**', 'italic': '*', 'strike': '~~', 'code': '`'}
_OBJ_RE = re.compile(
    r'\{\{((?:person|chip|image|footnote|page-break|column-break|rule|equation|auto|date|object)'
    r'[^{}\n]*)\}\}')
_LINK_RE = re.compile(r'\[((?:\\.|[^\]\\\n])*)\]\(((?:[^()\s]|\([^()\s]*\))+)\)')
_HEAD_RE = re.compile(r'^(#{1,6})[ \t]+(.*)$')
_LIST_RE = re.compile(r'^([ \t]*)([-*+]|\d{1,3}[.)])[ \t]+(.*)$')
_CHECK_RE = re.compile(r'^\[[ xX]\](?:[ \t]+|$)(.*)$')


# -- text styles -------------------------------------------------------------

def attrs_of(style):
    """The markdown-visible part of a Docs textStyle."""
    out = {}
    if style.get('bold'):
        out['bold'] = True
    if style.get('italic'):
        out['italic'] = True
    if style.get('strikethrough'):
        out['strike'] = True
    font = style.get('weightedFontFamily', {}).get('fontFamily', '')
    if font.lower() in MONO_FONTS:
        out['code'] = True
    link = style.get('link')
    if link:
        if link.get('url'):
            out['link'] = link['url']
        elif link.get('headingId') or link.get('heading'):
            out['link'] = '#heading:' + (link.get('headingId') or link['heading'].get('id', ''))
        elif link.get('bookmarkId') or link.get('bookmark'):
            out['link'] = '#bookmark:' + (link.get('bookmarkId') or link['bookmark'].get('id', ''))
        elif link.get('tabId'):
            out['link'] = '#tab:' + link['tabId']
    return out


def link_value(url):
    for prefix, key in (('#heading:', 'headingId'), ('#bookmark:', 'bookmarkId'),
                        ('#tab:', 'tabId')):
        if url.startswith(prefix):
            return {key: url[len(prefix):]}
    return {'url': url}


def style_for(attrs):
    """(textStyle, fields) that set exactly these markdown attributes."""
    style, fields = {}, []
    for name, value in attrs.items():
        if name == 'bold':
            fields.append('bold')
            if value:
                style['bold'] = True
        elif name == 'italic':
            fields.append('italic')
            if value:
                style['italic'] = True
        elif name == 'strike':
            fields.append('strikethrough')
            if value:
                style['strikethrough'] = True
        elif name == 'code':
            fields.append('weightedFontFamily')
            if value:
                style['weightedFontFamily'] = {'fontFamily': MONO}
        elif name == 'link':
            fields.append('link')
            if value:
                style['link'] = link_value(value)
    return style, ','.join(fields)


# -- render ------------------------------------------------------------------

def escape(text, full=False):
    out = []
    n = len(text)
    bracket = '](' in text
    for i, c in enumerate(text):
        esc = False
        if c in '\\*`':
            esc = True
        elif c == '_':
            before = text[i - 1] if i else ' '
            after = text[i + 1] if i + 1 < n else ' '
            esc = full or not (before.isalnum() and after.isalnum())
        elif c == '~':
            esc = text[i:i + 2] == '~~' or text[i - 1:i + 1] == '~~'
        elif c == '[':
            esc = full or bracket
        elif c == '{':
            esc = text[i:i + 2] == '{{' or text[i - 1:i + 1] == '{{'
        elif c == '<':
            esc = bool(re.match(r'<(br>|vt>|!--)', text[i:]))
        elif full and not c.isalnum() and c != OBJ and c not in '\x0b\n':
            esc = True
        out.append('\\' + c if esc else c)
    return ''.join(out)


def _escape_start(line):
    if re.match(r'^([#>|%+]|-{1,}|[ \t]|\[[ xX]\])', line):
        return '\\' + line
    m = re.match(r'^(\d{1,3})([.)][ \t].*)$', line)
    if m:
        return m.group(1) + '\\' + m.group(2)
    return line


def _segments(text, runs, objs):
    """[(chunk, attrs)] with equal neighbours merged."""
    cuts = {0, len(text)}
    for a, b, _ in runs:
        cuts.add(min(a, len(text)))
        cuts.add(min(b, len(text)))
    for i in objs:
        if i < len(text):
            cuts.update((i, i + 1))
    cuts = sorted(cuts)
    out = []
    j = 0
    for a, b in zip(cuts, cuts[1:]):
        while j < len(runs) and runs[j][1] <= a:
            j += 1
        attrs = runs[j][2] if j < len(runs) and runs[j][0] <= a else {}
        if a in objs:
            out.append([None, attrs, objs[a]])
        elif out and out[-1][0] is not None and out[-1][1] == attrs:
            out[-1][0] += text[a:b]
        else:
            out.append([text[a:b], attrs, None])
    return out


def _inline(text, runs, objs, br, full=False, plain=False):
    out, stack = [], []

    def close_to(depth):
        while len(stack) > depth:
            name, value = stack.pop()
            out.append('](%s)' % value if name == 'link' else _MARK[name])

    for chunk, attrs, label in _segments(text, [] if plain else runs, objs):
        attrs = dict(attrs)
        if attrs.get('code') and (chunk is None or '`' in chunk):
            del attrs['code']
        lead = trail = ''
        if chunk is not None and attrs:
            # markers never touch a space, so move the spaces outside
            core = chunk.strip(' \t\x0b\n')
            if not core:
                attrs = {}
            elif not attrs.get('code'):
                start = chunk.index(core[0])
                lead, trail = chunk[:start], chunk[start + len(core):]
                chunk = core
        want = [(n, attrs[n]) for n in ('link', 'bold', 'italic', 'strike', 'code') if n in attrs]
        keep = 0
        while keep < len(stack) and stack[keep] in want:
            keep += 1
        close_to(keep)
        out.append(_text_out(lead, br, full))
        for item in want:
            if item not in stack:
                stack.append(item)
                out.append('[' if item[0] == 'link' else _MARK[item[0]])
        if chunk is None:
            out.append('{{%s}}' % label)
        elif attrs.get('code'):
            out.append(chunk)
        else:
            out.append(_text_out(chunk, br, full))
        if trail:
            close_to(0)
            out.append(_text_out(trail, br, full))
    close_to(0)
    return ''.join(out)


def _text_out(chunk, br, full):
    return escape(chunk, full).replace('\x0b', br[0]).replace('\n', br[1])


def inline(text, runs, objs, br=('<br>', '<br>'), start_of_line=False):
    """Markdown of one paragraph's text. The text always survives a parse."""
    for full, plain in ((False, False), (True, False), (True, True)):
        md = _inline(text, runs, objs, br, full, plain)
        if start_of_line:
            md = _escape_start(md)
        if parse_inline(md, cell=br[0] == '<vt>')[0] == text:
            return md
    return md


def para_runs(p):
    return [(a, b, attrs_of(s)) for a, b, s, _ in p.runs]


def para_objs(p):
    return dict((i, v[1]) for i, v in p.objs.items())


def is_opaque(p):
    body = p.body_text
    return bool(body) and not body.replace(OBJ, '').strip()


def prefix(named, lst):
    if lst:
        kind, level = lst
        mark = {'bullet': '- ', 'number': '1. ', 'checkbox': '- [ ] '}[kind]
        return '  ' * level + mark
    if named.startswith('HEADING_'):
        return '#' * int(named[-1]) + ' '
    return {'TITLE': '% ', 'SUBTITLE': '%% '}.get(named, '')


def render_para(p):
    """One markdown line, or None for an empty paragraph."""
    body = p.body_text
    if not body:
        return None
    if is_opaque(p):
        return '<!-- keep: %s -->' % ', '.join(p.objs[i][1] for i in sorted(p.objs) if i < len(body))
    lst = (p.list_kind, p.level) if p.list_kind else None
    head = prefix(p.named, lst)
    return head + inline(body, para_runs(p), para_objs(p), start_of_line=True)


def cell_content(cell):
    """(text, runs, objs) of a cell, paragraphs joined with a newline."""
    text, runs, objs, n = [], [], {}, 0
    paras = cell.paras
    for p in paras:
        body = p.body_text + '\n'
        text.append(body)
        runs.extend((a + n, b + n, attrs) for a, b, attrs in para_runs(p))
        for i, v in p.objs.items():
            objs[i + n] = v[1]
        n += len(body)
    return ''.join(text)[:-1] if text else '', runs, objs


def render_cell(cell):
    text, runs, objs = cell_content(cell)
    if any(isinstance(b, Table) for b in cell.blocks):
        return None
    return inline(text, runs, objs, br=('<vt>', '<br>')).replace('|', '\\|')


def render_table(table):
    """Markdown table, or a keep line when it holds a nested table."""
    rows = [[render_cell(c) for c in r.cells] for r in table.rows]
    if not rows or any(c is None for r in rows for c in r):
        return '<!-- keep: nested table %s -->' % table.number
    lines = ['| %s |' % ' | '.join(r) for r in rows]
    lines.insert(1, '|%s' % (' --- |' * len(rows[0])))
    return '\n'.join(lines)


def render_blocks(blocks, counter=None):
    """[(markdown, model block)] for top-level blocks; empty paragraphs skipped."""
    out = []
    for b in blocks:
        if isinstance(b, Para):
            md = render_para(b)
        elif isinstance(b, Table):
            md = render_table(b)
        else:
            md = '<!-- keep: %s -->' % b.kind
        if md is not None:
            out.append((md, b))
    return out


def join(rendered):
    """Join rendered lines. List items stay together, other blocks get a blank line."""
    out, prev = [], None
    for md in rendered:
        is_list = bool(_LIST_RE.match(md))
        if out and not (is_list and prev):
            out.append('')
        out.append(md)
        prev = is_list
    return '\n'.join(out)


# -- parse -------------------------------------------------------------------

def parse_inline(md, cell=False):
    """(text, runs, objs) of one line of markdown."""
    text, flags, runs, objs = [], {}, [], {}
    state = {'n': 0}

    def emit(chunk, extra=None):
        attrs = dict(flags)
        if extra:
            attrs.update(extra)
        a = state['n']
        b = a + len(chunk)
        if runs and runs[-1][2] == attrs and runs[-1][1] == a:
            runs[-1] = (runs[-1][0], b, attrs)
        else:
            runs.append((a, b, attrs))
        text.append(chunk)
        state['n'] = b

    def closes(mark, start):
        """Is there a closing mark after `start` that does not follow a space?"""
        i = md.find(mark, start)
        while i != -1:
            if not md[i - 1].isspace() and md[i - 1] != '\\' or md[i - 2:i] == '\\\\':
                return True
            i = md.find(mark, i + 1)
        return False

    def scan(src_start, src_end):
        i = src_start
        while i < src_end:
            c = md[i]
            if c == '\\' and i + 1 < src_end and not md[i + 1].isalnum():
                emit(md[i + 1])
                i += 2
                continue
            if c == '`':
                j = md.find('`', i + 1, src_end)
                if j > i + 1:
                    emit(md[i + 1:j], {'code': True})
                    i = j + 1
                    continue
            if c == '{':
                m = _OBJ_RE.match(md, i, src_end)
                if m:
                    objs[state['n']] = m.group(1).strip()
                    emit(OBJ)
                    i = m.end()
                    continue
            if c == '<':
                if md.startswith('<br>', i):
                    emit('\n' if cell else '\x0b')
                    i += 4
                    continue
                if md.startswith('<vt>', i):
                    emit('\x0b')
                    i += 4
                    continue
            if c == '[' and 'link' not in flags:
                m = _LINK_RE.match(md, i, src_end)
                if m:
                    flags['link'] = m.group(2)
                    scan(m.start(1), m.end(1))
                    del flags['link']
                    i = m.end()
                    continue
            mark = name = None
            if md.startswith('**', i):
                mark, name = '**', 'bold'
            elif md.startswith('~~', i):
                mark, name = '~~', 'strike'
            elif c == '*':
                mark, name = '*', 'italic'
            elif c == '_':
                before = md[i - 1] if i else ' '
                after = md[i + 1] if i + 1 < len(md) else ' '
                if not (before.isalnum() and after.isalnum()):
                    mark, name = '_', 'italic'
            if mark:
                before = md[i - 1] if i else ' '
                after = md[i + len(mark)] if i + len(mark) < len(md) else ' '
                if name in flags and not before.isspace():
                    del flags[name]
                    i += len(mark)
                    continue
                if name not in flags and not after.isspace() and closes(mark, i + len(mark) + 1):
                    flags[name] = True
                    i += len(mark)
                    continue
                emit(mark)
                i += len(mark)
                continue
            emit(c)
            i += 1

    scan(0, len(md))
    return ''.join(text), [r for r in runs if r[2]], objs


def block(text='', named='NORMAL_TEXT', lst=None, runs=(), objs=None):
    return {'kind': 'p', 'named': named, 'list': lst, 'text': text,
            'runs': list(runs), 'objs': dict(objs or {})}


def parse_line(line):
    """A paragraph block from one line."""
    named, lst, rest = 'NORMAL_TEXT', None, line
    m = _HEAD_RE.match(line)
    if m:
        named, rest = 'HEADING_%d' % len(m.group(1)), m.group(2)
    elif line.startswith('% '):
        named, rest = 'TITLE', line[2:]
    elif line.startswith('%% '):
        named, rest = 'SUBTITLE', line[3:]
    else:
        m = _LIST_RE.match(line)
        if m:
            level = min(8, len(m.group(1).replace('\t', '  ')) // 2)
            rest = m.group(3)
            if m.group(2)[0].isdigit():
                lst = ('number', level)
            else:
                c = _CHECK_RE.match(rest)
                if c:
                    lst, rest = ('checkbox', level), c.group(1)
                else:
                    lst = ('bullet', level)
    text, runs, objs = parse_inline(rest)
    return block(text, named, lst, runs, objs)


def split_row(line):
    cells = re.split(r'(?<!\\)\|', line.strip())
    if cells and not cells[0].strip():
        cells = cells[1:]
    if cells and not cells[-1].strip():
        cells = cells[:-1]
    return [c.strip().replace('\\|', '|') for c in cells]


def split_blocks(source):
    """The markdown source cut into one string per block."""
    lines = source.replace('\r\n', '\n').split('\n')
    out, i, n = [], 0, len(lines)
    while i < n:
        line = lines[i]
        if not line.strip():
            i += 1
            continue
        if line.startswith('<!--'):
            j = i
            while j < n - 1 and '-->' not in lines[j]:
                j += 1
            out.append('\n'.join(lines[i:j + 1]).rstrip())
            i = j + 1
            continue
        if line.startswith('```'):
            j = i + 1
            while j < n and not lines[j].startswith('```'):
                j += 1
            out.append('\n'.join(lines[i:j + 1]))
            i = j + 1
            continue
        if line.lstrip().startswith('|'):
            j = i
            while j < n and lines[j].lstrip().startswith('|'):
                j += 1
            out.append('\n'.join(x.strip() for x in lines[i:j]))
            i = j
            continue
        out.append(line.rstrip())
        i += 1
    return out


def parse_block(source):
    """A list of blocks for one string of split_blocks (a fence gives several)."""
    if source.startswith('<!--'):
        m = re.match(r'^<!--\s*keep:\s*(.*?)\s*-->$', source)
        if m:
            return [{'kind': 'keep', 'label': m.group(1)}]
        return [{'kind': 'comment', 'text': source}]
    if source.startswith('```'):
        body = source.split('\n')[1:]
        if body and body[-1].startswith('```'):
            body = body[:-1]
        return [block(x, runs=[(0, len(x), {'code': True})] if x else []) for x in body]
    if source.startswith('|'):
        rows = [split_row(x) for x in source.split('\n')]
        if len(rows) > 1 and all(re.match(r'^:?-+:?$', c) for c in rows[1]):
            del rows[1]
        width = max(len(r) for r in rows)
        return [{'kind': 'table', 'rows': [
            [parse_inline(c, cell=True) for c in r + [''] * (width - len(r))] for r in rows]}]
    return [parse_line(source)]


# Markdown that has no form in a Google Doc made through the API. It stays as it was typed.
_UNSHOWN = [re.compile(x, re.M) for x in (
    r'^\s*>.*$', r'^\s*([-*_])(?:\s*\1){2,}\s*$', r'!\[[^\]\n]*\]\([^)\n]*\)', r'\[\^[^\]\n]+\]', r'^=+\s*$',
    r'^\s*\[[^\]\n]+\]:\s*\S.*$', r'\[[^\]\n]+\]\[[^\]\n]*\]',
    r'</?(?:a|b|i|u|em|strong|p|div|span|img|h[1-6]|ul|ol|li|sub|sup|pre|details|summary)\b[^>\n]*>')]
_TICKED = re.compile(r'^\s*[-*+][ \t]+\[[xX]\][ \t]+(.*)$', re.M)


def unshown(source):
    """Notes about markdown that will not look like what it means."""
    text = source if '\n' in source else source.replace('\\n', '\n')
    text = '\n'.join(b for b in split_blocks(text) if not b.startswith(('<!--', '```')))
    text = re.sub(r'`[^`\n]+`', '', text)
    found = []
    for pattern in _UNSHOWN:
        found += [m.group(0).strip() for m in pattern.finditer(text)]
    notes = []
    if found:
        notes.append('Readers see this as it was typed, a Google Doc has no such markdown: %s%s.%s' % (
            ', '.join('"%s"' % short(x, 40) for x in found[:4]), ' and %d more' % (len(found) - 4) if len(found) > 4 else '',
            ' Pictures: gdoc.py image DOC --url URL.' if any(x.startswith('![') for x in found) else ''))
    ticked = [short(m.group(1), 40) for m in _TICKED.finditer(text)]
    if ticked:
        notes.append('The box is there but empty, the API cannot tick it: %s.' % ', '.join('"%s"' % t for t in ticked[:4]))
    return notes


def parse(source):
    """All blocks of a markdown text."""
    out = []
    for s in split_blocks(source):
        out.extend(parse_block(s))
    return out
