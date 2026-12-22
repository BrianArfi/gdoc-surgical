# python-ok: public skill, runs on strangers' machines with no build step; plugin directories reject binaries
"""Whole blocks: insert and delete paragraphs and tables, and table arithmetic.

A block spec is a dict:
  {'kind': 'p', 'text', 'styles': [(a, b, textStyle)], 'pstyle', 'list': (kind, level)
   or None, 'image': (url, width) or None}
  {'kind': 't', 'rows': [[[paragraph spec, ...] per cell] per row]}
"""
from . import NOT_FOUND, GdocError, u16
from .model import Para, Table

TEXT_FIELDS = ('bold,italic,underline,strikethrough,smallCaps,backgroundColor,'
               'foregroundColor,fontSize,weightedFontFamily,baselineOffset,link')
PRESETS = {'bullet': 'BULLET_DISC_CIRCLE_SQUARE', 'number': 'NUMBERED_DECIMAL_ALPHA_ROMAN',
           'checkbox': 'BULLET_CHECKBOX'}
NORMAL = {'namedStyleType': 'NORMAL_TEXT'}


def para_spec(text='', styles=(), pstyle=None, lst=None, image=None):
    return {'kind': 'p', 'text': text, 'styles': list(styles),
            'pstyle': dict(pstyle or NORMAL), 'list': lst, 'image': image}


# -- table arithmetic ---------------------------------------------------------
# The only place that knows how much index space a table takes. It is checked
# against the emulator by the tests and has to be checked once against Google.

def cell_text_index(table_start, row, col, columns):
    """Index of the text of cell (row, col) in a NEW, empty table."""
    return table_start + 1 + row * (1 + 2 * columns) + 1 + 2 * col + 1


def empty_table_length(rows, columns):
    return 2 + rows * (1 + 2 * columns)


def new_row_text_index(row_start, col):
    """Cell text in a row just inserted at `row_start`."""
    return row_start + 2 + 2 * col


def new_column_text_index(old_cell_end, row):
    """Cell text in a column just inserted right of the cell ending at `old_cell_end`.
    Each earlier row already gained one empty cell of 2."""
    return old_cell_end + 2 * row + 1


# -- requests -----------------------------------------------------------------

def paragraph_style(seg, start, end, pstyle, extra=()):
    fields = sorted(set(k for k in pstyle if k != 'headingId') | set(extra)
                    | {'namedStyleType'})
    value = dict((k, v) for k, v in pstyle.items() if k != 'headingId')
    value.setdefault('namedStyleType', 'NORMAL_TEXT')
    return {'updateParagraphStyle': {'range': seg.range(start, end), 'paragraphStyle': value,
                                     'fields': ','.join(fields)}}


def text_style(seg, start, end, style, fields=None):
    return {'updateTextStyle': {'range': seg.range(start, end), 'textStyle': style,
                                'fields': fields or ','.join(sorted(style))}}


def run_requests(seg, start, spec, reset=True):
    """Text styles of a paragraph spec whose text starts at `start`."""
    text = spec['text']
    out = []
    if text and reset:
        out.append(text_style(seg, start, start + u16(text), {}, TEXT_FIELDS))
    for a, b, style in spec['styles']:
        if style and b > a:
            out.append(text_style(seg, start + u16(text[:a]), start + u16(text[:b]), style))
    return out


def fill_cell(seg, index, paras):
    """Put paragraph specs into an empty cell whose text starts at `index`."""
    text = '\n'.join(p['text'] for p in paras)
    if not text:
        return []
    out = [{'insertText': {'location': seg.location(index), 'text': text}}]
    at = index
    for p in paras:
        length = u16(p['text'])
        if p['pstyle'] != NORMAL:
            out.append(paragraph_style(seg, at, at + length + 1, p['pstyle']))
        out.extend(run_requests(seg, at, p, reset=False))
        at += length + 1
    return out


def cell_length(paras):
    """Index space of the text of a filled cell, without its last newline."""
    return u16('\n'.join(p['text'] for p in paras))


def insert_table(seg, at, rows):
    """(requests, length) of a table inserted at `at`. The table starts at at + 1."""
    columns = max(len(r) for r in rows)
    out = [{'insertTable': {'location': seg.location(at), 'rows': len(rows),
                            'columns': columns}}]
    total = empty_table_length(len(rows), columns)
    for r in range(len(rows) - 1, -1, -1):
        for c in range(len(rows[r]) - 1, -1, -1):
            out.extend(fill_cell(seg, cell_text_index(at + 1, r, c, columns), rows[r][c]))
            total += cell_length(rows[r][c])
    return out, total


# -- insert -------------------------------------------------------------------

def _groups(specs):
    out = []
    for s in specs:
        if s['kind'] == 'p' and out and out[-1][0] == 'p':
            out[-1][1].append(s)
        else:
            out.append((s['kind'], [s]))
    return out


def _is_empty(block):
    return isinstance(block, Para) and block.text == '\n' and not block.objs


def _level_text(spec, anchor):
    """The text to insert: list levels are given to Google as leading tabs."""
    lst = spec['list']
    if not lst or _keeps_bullet(spec, anchor):
        return spec['text']
    return '\t' * lst[1] + spec['text']


def _keeps_bullet(spec, anchor):
    """Does the bullet inherited from the anchor paragraph already fit?"""
    return (anchor.bullet is not None and spec['list'] is not None
            and tuple(spec['list']) == (anchor.list_kind, anchor.level))


def insert_blocks(batch, seg, blocks, k, specs):
    """Insert `specs` before blocks[k] (k == len(blocks): at the end)."""
    if not specs:
        raise GdocError('Nothing to insert.', NOT_FOUND)
    before = blocks[k - 1] if 0 < k <= len(blocks) else None
    after = blocks[k] if k < len(blocks) else None
    fill = False
    if after is None and _is_empty(before) and before.cell is None:
        after, before, fill = before, blocks[k - 2] if k > 1 else None, True
    elif after is not None and _is_empty(after) and k == len(blocks) - 1:
        fill = True
    groups = _groups(specs)
    if isinstance(after, Para) and not (specs[0]['kind'] == 't' and isinstance(before, Para)
                                        and not fill):
        at_next, anchor = True, after
        at = after.start
    elif isinstance(before, Para):
        at_next, anchor = False, before
        at = before.end - 1
    else:
        raise GdocError('There is no paragraph to insert next to. Pick another place with '
                        '--after "text".', NOT_FOUND)

    requests = []
    for g in range(len(groups) - 1, -1, -1):
        kind, items = groups[g]
        if kind == 't':
            requests.extend(insert_table(seg, at, items[0]['rows'])[0])
            continue
        text = '\n'.join(_level_text(p, anchor) for p in items)
        if at_next:
            next_is_table = g + 1 < len(groups) and groups[g + 1][0] == 't'
            if not (next_is_table or (fill and g == len(groups) - 1)):
                text += '\n'
        elif not (g and groups[g - 1][0] == 't'):
            text = '\n' + text
        if text:
            requests.append({'insertText': {'location': seg.location(at), 'text': text}})

    # Where everything ended up, then styles, then images, bullets last.
    f = at if at_next else at + 1
    placed, empties, previous = [], [], None
    for kind, items in groups:
        if kind == 't':
            if previous == 't' or (at_next and previous != 'p'):
                empties.append(f)
                f += 1
            rows = items[0]['rows']
            f += empty_table_length(len(rows), max(len(r) for r in rows))
            f += sum(cell_length(c) for r in rows for c in r)
        else:
            for p in items:
                length = u16(_level_text(p, anchor))
                placed.append((p, f, length))
                f += length + 1
        previous = kind
    if not at_next and previous == 't':
        empties.append(f)
    for index in empties:
        requests.append(paragraph_style(seg, index, index + 1, NORMAL))
        if anchor.bullet is not None:
            requests.append({'deleteParagraphBullets': {'range': seg.range(index, index + 1)}})
    for p, start, length in placed:
        requests.append(paragraph_style(seg, start, start + length + 1, p['pstyle']))
        tabs = length - u16(p['text'])
        requests.extend(run_requests(seg, start + tabs, p))
    for p, start, length in placed:
        if p.get('image'):
            url, width = p['image']
            image = {'location': seg.location(start), 'uri': url}
            if width:
                image['objectSize'] = {'width': {'magnitude': float(width), 'unit': 'PT'}}
            requests.append({'insertInlineImage': image})
    requests.extend(_bullets(seg, placed, anchor))
    batch.add(seg, at, at, requests)


def _bullets(seg, placed, anchor):
    """createParagraphBullets per run of equal list kind, from the last one up."""
    runs = []
    for p, start, length in placed:
        kind = p['list'][0] if p['list'] else None
        keep = _keeps_bullet(p, anchor)
        end = start + length + 1
        if runs and runs[-1][0] == (kind, keep) and runs[-1][2] == start:
            runs[-1][2] = end
        else:
            runs.append([(kind, keep), start, end])
    out = []
    for (kind, keep), start, end in reversed(runs):
        if keep:
            continue
        if anchor.bullet is not None:
            out.append({'deleteParagraphBullets': {'range': seg.range(start, end)}})
        if kind:
            out.append({'createParagraphBullets': {'range': seg.range(start, end),
                                                   'bulletPreset': PRESETS[kind]}})
    return out


# -- delete -------------------------------------------------------------------

def restore_paragraph(seg, index, keep, lose):
    """After a merge, the paragraph at `index` carries the style of `lose`.
    Give it back the style and bullet of `keep`."""
    out = []
    if keep.pstyle != lose.pstyle:
        out.append(paragraph_style(seg, index, index + 1, keep.pstyle,
                                   [k for k in lose.pstyle if k != 'headingId']))
    a, b = keep.bullet is not None and (keep.list_kind, keep.level), \
        lose.bullet is not None and (lose.list_kind, lose.level)
    if a != b:
        if b:
            out.append({'deleteParagraphBullets': {'range': seg.range(index, index + 1)}})
        if a:
            out.append({'createParagraphBullets': {
                'range': seg.range(index, index + 1), 'bulletPreset': PRESETS[a[0]]}})
    return out


def delete_blocks(batch, seg, blocks, a, b):
    """Delete blocks[a..b] including both.

    Docs never removes the last newline of a body, header or cell, nor the one
    before a table. Without an earlier paragraph to join, that line is emptied
    and stays. The return value says so, or is '' when the lines are gone."""
    first, last = blocks[a], blocks[b]
    for block in blocks[a:b + 1]:
        if not isinstance(block, (Para, Table)):
            raise GdocError('This part holds a %s, which cannot be deleted here. Delete it '
                            'in the browser.' % block.kind, NOT_FOUND)
    start, end = first.start, last.end
    extra, note = [], ''
    follows = blocks[b + 1] if b + 1 < len(blocks) else None
    if isinstance(last, Para) and (follows is None or isinstance(follows, Table)):
        end -= 1
        previous = blocks[a - 1] if a else None
        if isinstance(previous, Para):
            # a table goes together with the newline before it, so no empty
            # line is left where the table and its following line were
            start -= 1
            extra = restore_paragraph(seg, start, previous, last)
        else:
            note = 'an empty line stays, Docs needs one here'
            if last.bullet is not None:
                extra = [{'deleteParagraphBullets': {'range': seg.range(start, start + 1)}}]
                note += ', its bullet is removed'
    if end <= start:
        raise GdocError('Nothing to delete: this is the last empty line.', NOT_FOUND)
    batch.add(seg, start, end,
              [{'deleteContentRange': {'range': seg.range(start, end)}}] + extra)
    return note
