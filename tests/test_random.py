# python-ok: public skill, runs on strangers' machines with no build step; plugin directories reject binaries
"""300 random documents with random edits, fixed seed.

A document is a plain Python value (`spec`). Every edit is made twice: by the
tool on the emulated document, and here on the value. The two must be equal in
every paragraph, style, link, table and object. Then `undo` must give back the
document as it was.
"""
import copy
import json
import random

from support import run
from gdoclib import GdocError, emulator, journal, model

SEED = 2026
DOCS = 300
STYLES = [{}, {}, {}, {'bold': True}, {'italic': True}, {'bold': True, 'underline': True},
          {'link': {'url': 'https://example.com/x'}}]
ODD = ['\U0001f680', 'caf\u00e9', '\u201cquo\u201d', '\U0001f469\u200d\U0001f4bb', ',', '.']
URL = 'https://example.com/new'


class Words(object):
    """Words that occur once in a document, so a match means one place."""

    def __init__(self, rng):
        self.rng, self.n = rng, 0

    def __call__(self):
        self.n += 1
        return '%sq%dz' % (self.rng.choice(['ka', 'lo', 'mi', 'su', 're']), self.n)


# -- the value -----------------------------------------------------------------
# paragraph: {'items': [[str or object dict, style]], 'named': str, 'bullet': None or level}
# table: {'rows': [[cell]]}, a cell is a list of paragraphs

def para(items, named='NORMAL_TEXT', bullet=None):
    return {'items': items, 'named': named, 'bullet': bullet}


def plain(text, style=None):
    return para([[text, style or {}]] if text else [])


def random_items(rng, word, size):
    items = []
    for i in range(size):
        if i:
            items.append([' ', {}])
        roll = rng.random()
        if roll < 0.08:
            items.append([{'person': {'personId': 'p%s' % word(), 'personProperties': {
                'name': 'Ana', 'email': 'a@example.com'}}}, {}])
        elif roll < 0.12:
            items.append([{'inlineObjectElement': {'inlineObjectId': 'kix.%s' % word()}}, {}])
        elif roll < 0.25:
            items.append([rng.choice(ODD), dict(rng.choice(STYLES))])
        else:
            items.append([word(), dict(rng.choice(STYLES))])
    return items


def random_para(rng, word):
    roll = rng.random()
    if roll < 0.1:
        return para([])
    p = para(random_items(rng, word, rng.randint(1, 7)))
    if roll < 0.25:
        p['named'] = 'HEADING_%d' % rng.randint(1, 3)
    elif roll < 0.45:
        p['bullet'] = rng.randint(0, 2)
    return p


def random_table(rng, word):
    cols = rng.randint(1, 4)

    def cell():
        roll = rng.random()
        if roll < 0.15:
            return [para([])]
        style = dict(rng.choice(STYLES))
        first = plain(word() + ' ' + word(), style)
        return [first, plain(word())] if roll > 0.9 else [first]

    return {'rows': [[cell() for _ in range(cols)] for _ in range(rng.randint(1, 4))]}


def random_doc(rng, word):
    def segment(size, tables):
        out = []
        for _ in range(size):
            out.append(random_para(rng, word))
            if tables and rng.random() < 0.2:
                out.append(random_table(rng, word))
                out.append(random_para(rng, word))
        return out

    tabs = [{'id': 't.0', 'body': segment(rng.randint(2, 7), True),
             'header': segment(1, False) if rng.random() < 0.3 else None}]
    if rng.random() < 0.3:
        tabs.append({'id': 't.1', 'body': segment(rng.randint(1, 4), True), 'header': None})
    return tabs


def build(tabs):
    def p_items(p):
        runs = [(x, s) for x, s in p['items']]
        bullet = None
        if p['bullet'] is not None:
            bullet = {'listId': 'kix.b'}
            if p['bullet']:
                bullet['nestingLevel'] = p['bullet']
        return emulator.para(runs, p['named'], bullet)

    def block(b):
        if 'items' in b:
            return p_items(b)
        return emulator.table([[[p_items(p) for p in cell] for cell in row]
                               for row in b['rows']])

    out = []
    for t in tabs:
        headers = None
        if t['header']:
            headers = {'kix.h' + t['id']: [i for b in t['header'] for i in block(b)]}
        tab = emulator.make_tab(t['id'], t['id'], emulator.body(*[block(b) for b in t['body']]),
                                headers=headers)
        tab['lists'] = {'kix.b': {'listProperties': {
            'nestingLevels': [emulator.LIST_GLYPHS['bullet']] * 9}}}
        out.append(tab)
    s = emulator.Service()
    s.add({'documentId': 'd', 'title': 'R', 'tabs': out})
    return s


def view(s, doc_id):
    """Everything in the document, without the invisible style of line breaks."""
    def strip(records):
        for r in records:
            if r['k'] == 'p':
                end = len(r['text']) - 1
                r['runs'] = [[a, min(b, end), st] for a, b, st in r['runs'] if a < end]
                merged = []
                for run_ in r['runs']:
                    if merged and merged[-1][2] == run_[2] and merged[-1][1] == run_[0]:
                        merged[-1][1] = run_[1]
                    else:
                        merged.append(run_)
                r['runs'] = merged
            elif r['k'] == 't':
                for row in r['rows']:
                    for cell in row:
                        strip(cell)
        return records

    doc = model.Doc(s.doc(doc_id).get())
    return dict((seg.key, strip(journal.records(seg.blocks))) for seg in doc.segments())


def new_cell(text, neighbour):
    """A cell of an added row or column keeps the paragraph style and bullet of
    the cell it was inserted next to."""
    last = neighbour[-1]
    return [para([[text, {}]] if text else [], last['named'], last['bullet'])]


def fills_last_line(holder, k):
    """Is holder[k] followed only by the empty line that ends this part?"""
    return (k + 2 == len(holder) and 'items' in holder[k + 1]
            and not holder[k + 1]['items'])


# -- places in the value ---------------------------------------------------------

def paragraphs(tabs):
    """(paragraph, list that holds it, index, in a cell, tab)"""
    out = []

    def walk(blocks, in_cell, tab):
        for i, b in enumerate(blocks):
            if 'items' in b:
                out.append((b, blocks, i, in_cell, tab))
            else:
                for row in b['rows']:
                    for cell in row:
                        walk(cell, True, tab)

    for t in tabs:
        walk(t['body'], False, t)
        walk(t['header'] or [], False, t)
    return out


def tables(tabs):
    return [b for t in tabs for b in t['body'] if 'rows' in b]


def is_word(item):
    return isinstance(item[0], str) and item[0].endswith('z') and 'q' in item[0]


def words_of(p):
    return [i for i, item in enumerate(p['items']) if is_word(item)]


def text_of(p, a=0, b=None):
    return ''.join(x for x, _ in p['items'][a:b])


# -- edits: each changes `tabs` and returns (command, arguments) or None ---------

def with_word(rng, tabs):
    found = [(p, i) for p, _, _, _, _ in paragraphs(tabs) for i in words_of(p)]
    return rng.choice(found) if found else (None, None)


def edit_replace(rng, word, tabs):
    p, i = with_word(rng, tabs)
    if p is None:
        return None
    old = p['items'][i][0]
    new = rng.choice([word(), word() + ' ' + word(), '\U0001f680 ' + word()])
    p['items'][i] = [new, p['items'][i][1]]
    return 'replace', ['--find', old, '--with', new]


def edit_phrase(rng, word, tabs):
    """Replace a sentence part where one word is different, added or gone."""
    spots = []
    for p, _, _, _, _ in paragraphs(tabs):
        for i in words_of(p):
            if i + 2 < len(p['items']) and is_word(p['items'][i + 2]):
                spots.append((p, i))
    if not spots:
        return None
    p, i = rng.choice(spots)
    old = text_of(p, i, i + 3)
    if any(not isinstance(x, str) for x, _ in p['items'][i:i + 3]):
        return None
    a, sp, b = p['items'][i:i + 3]
    how = rng.choice(['change', 'add', 'remove'])
    if how == 'change':
        part = [a, sp, [word(), b[1]]]
    elif how == 'add':
        # typed before the second word, so it takes the style of the space
        # before it, and never stretches a link
        style = dict((k, v) for k, v in sp[1].items() if k != 'link')
        part = [a, sp, [word(), style], [' ', style], b]
    else:
        part = [a]
    p['items'][i:i + 3] = part
    return 'replace', ['--find', old, '--with', ''.join(x for x, _ in part)]


def edit_link(rng, word, tabs):
    p, i = with_word(rng, tabs)
    if p is None:
        return None
    if p['items'][i][1].get('link') == {'url': URL}:
        return None
    p['items'][i] = [p['items'][i][0], dict(p['items'][i][1], link={'url': URL})]
    return 'link', ['--find', p['items'][i][0], '--url', URL]


def edit_style(rng, word, tabs):
    p, i = with_word(rng, tabs)
    if p is None:
        return None
    name = rng.choice(['bold', 'italic', 'underline'])
    if p['items'][i][1].get(name):
        return None
    p['items'][i] = [p['items'][i][0], dict(p['items'][i][1], **{name: True})]
    return 'style', ['--find', p['items'][i][0], '--' + name]


def edit_heading(rng, word, tabs):
    p, i = with_word(rng, tabs)
    if p is None:
        return None
    level = rng.choice([n for n in (1, 2, 3) if p['named'] != 'HEADING_%d' % n])
    p['named'] = 'HEADING_%d' % level
    return 'style', ['--find', p['items'][i][0], '--heading', str(level)]


def edit_set_cell(rng, word, tabs):
    all_tables = tables(tabs)
    if not all_tables:
        return None
    n = rng.randrange(len(all_tables))
    rows = all_tables[n]['rows']
    r, c = rng.randrange(len(rows)), rng.randrange(len(rows[0]))
    if len(rows[r][c]) != 1:
        return None
    p = rows[r][c][0]
    new = word()
    style = p['items'][0][1] if p['items'] else {}
    if p['items']:
        # the space between two old words is not part of the change
        new = new + ' ' + word()
    p['items'] = [[new, style]]
    return 'set-cell', ['--table', str(n), '--row', str(r), '--col', str(c), '--with', new]


def edit_add_row(rng, word, tabs):
    all_tables = tables(tabs)
    if not all_tables:
        return None
    n = rng.randrange(len(all_tables))
    rows = all_tables[n]['rows']
    r = rng.randrange(len(rows))
    values = [word() if rng.random() < 0.8 else '' for _ in rows[0]]
    rows.insert(r + 1, [new_cell(v, cell) for v, cell in zip(values, rows[r])])
    return 'add-row', ['--table', str(n), '--row', str(r), '--cells', '|'.join(values)]


def cell_word(cells):
    for cell in cells:
        for p in cell:
            if p['items']:
                return p['items'][0][0].split()[0]
    return None


def edit_delete_row(rng, word, tabs):
    all_tables = tables(tabs)
    if not all_tables:
        return None
    n = rng.randrange(len(all_tables))
    rows = all_tables[n]['rows']
    r = rng.randrange(len(rows))
    expect = cell_word(rows[r])
    if len(rows) == 1 or not expect:
        return None
    del rows[r]
    return 'delete-row', ['--table', str(n), '--row', str(r), '--expect', expect]


def edit_add_col(rng, word, tabs):
    all_tables = tables(tabs)
    if not all_tables:
        return None
    n = rng.randrange(len(all_tables))
    rows = all_tables[n]['rows']
    c = rng.randrange(len(rows[0]))
    values = [word() for _ in rows]
    for row, v in zip(rows, values):
        row.insert(c + 1, new_cell(v, row[c]))
    return 'add-col', ['--table', str(n), '--col', str(c), '--cells', '|'.join(values)]


def edit_delete_col(rng, word, tabs):
    all_tables = tables(tabs)
    if not all_tables:
        return None
    n = rng.randrange(len(all_tables))
    rows = all_tables[n]['rows']
    c = rng.randrange(len(rows[0]))
    expect = cell_word([row[c] for row in rows])
    if len(rows[0]) == 1 or not expect:
        return None
    for row in rows:
        del row[c]
    return 'delete-col', ['--table', str(n), '--col', str(c), '--expect', expect]


def edit_insert(rng, word, tabs):
    p, i = with_word(rng, tabs)
    if p is None:
        return None
    holder, k = next((h, k) for q, h, k, _, _ in paragraphs(tabs) if q is p)
    anchor, new = p['items'][i][0], word() + ' ' + word()
    side = rng.choice(['after', 'before'])
    if side == 'after' and fills_last_line(holder, k):
        holder[k + 1] = plain(new)
    else:
        holder.insert(k + 1 if side == 'after' else k, plain(new))
    return 'insert', ['--' + side, anchor, '--text', new]


def edit_add_table(rng, word, tabs):
    spots = [(p, h, k, i) for p, h, k, in_cell, t in paragraphs(tabs)
             if not in_cell and h is t['body'] for i in words_of(p)]
    if not spots:
        return None
    p, holder, k, i = rng.choice(spots)
    values = [[word(), word()], [word(), '']]
    new = {'rows': [[[plain(v)] for v in row] for row in values]}
    fills = fills_last_line(holder, k)
    holder.insert(k + 1, new)
    # the Docs API puts a newline before the table it inserts at the end of a
    # paragraph, so an empty paragraph follows the new table
    if fills:
        # the empty last line is used: the new newline lands before the table
        holder.insert(k + 1, para([]))
    else:
        holder.insert(k + 2, para([]))
    args = ['--after', p['items'][i][0]]
    for row in values:
        args += ['--rows', '|'.join(row)]
    return 'add-table', args


def edit_delete(rng, word, tabs):
    p, i = with_word(rng, tabs)
    if p is None:
        return None
    holder, k = next((h, k) for q, h, k, _, _ in paragraphs(tabs) if q is p)
    anchor = p['items'][i][0]
    last = k + 1 == len(holder) or 'rows' in holder[k + 1]
    if last and (k == 0 or 'rows' in holder[k - 1]):
        # Docs needs a line here: it is emptied, and loses its bullet
        holder[k] = para([], holder[k]['named'])
    else:
        del holder[k]
    return 'delete', ['--paragraph', anchor, '--expect', anchor]


def edit_apply(rng, word, tabs):
    """Several operations in one write, each in its own paragraph."""
    spots = [(p, rng.choice(words_of(p))) for p, _, _, _, _ in paragraphs(tabs) if words_of(p)]
    if len(spots) < 2:
        return None
    ops = []
    for p, i in rng.sample(spots, min(len(spots), 4)):
        old, style = p['items'][i]
        if rng.random() < 0.5 or style.get('bold'):
            new = word()
            p['items'][i] = [new, style]
            ops.append({'op': 'replace', 'find': old, 'with': new})
        else:
            p['items'][i] = [old, dict(style, bold=True)]
            ops.append({'op': 'style', 'find': old, 'bold': True})
    return 'apply', [json.dumps(ops)]


EDITS = [edit_replace, edit_phrase, edit_link, edit_style, edit_heading, edit_set_cell,
         edit_add_row, edit_delete_row, edit_add_col, edit_delete_col, edit_insert,
         edit_add_table, edit_delete, edit_apply]

# Refusals that are the right answer: (command, part of the message)
ALLOWED_WRITE = ()
ALLOWED_UNDO = ('would have to recreate an image or a chip',)


def test_random_documents_and_edits(tmp_path, monkeypatch):
    monkeypatch.setenv('GDOC_SURGICAL_CACHE', str(tmp_path))
    ops_file = tmp_path / 'ops.json'
    done, failures = {}, {}
    for n in range(DOCS):
        rng = random.Random(SEED * 1000 + n)
        word = Words(rng)
        tabs = random_doc(rng, word)
        doc_id = 'd'
        s = build(tabs)
        doc_id = 'r%d' % n
        s.docs[doc_id] = s.docs['d']
        s.docs[doc_id].data['documentId'] = doc_id
        for step in range(3):
            edit = rng.choice(EDITS)
            wanted = copy.deepcopy(tabs)
            made = edit(rng, word, wanted)
            if made is None:
                continue
            command, args = made
            if command == 'apply':
                ops_file.write_text(args[0], encoding='utf-8')
                args = [str(ops_file)]
            where = 'doc %d step %d: %s %s' % (n, step, command, args)
            before = view(s, doc_id)
            try:
                try:
                    code, out = run(s, command, doc_id, *args)
                except GdocError as exc:
                    assert view(s, doc_id) == before, where
                    if any(text in exc.message for text in ALLOWED_WRITE):
                        continue
                    raise AssertionError('refused: ' + exc.message)
                assert code == 0 and '(verified' in out, out
                expected = view(build(wanted), 'd')
                assert view(s, doc_id) == expected, differs(view(s, doc_id), expected)
                done[command] = done.get(command, 0) + 1
                try:
                    code, out = run(s, 'undo', doc_id)
                except GdocError as exc:
                    assert view(s, doc_id) == expected, 'a refused undo wrote'
                    if any(text in exc.message for text in ALLOWED_UNDO):
                        tabs = wanted
                        continue
                    raise AssertionError('undo refused: ' + exc.message)
                assert code == 0 and '(verified' in out, out
                assert view(s, doc_id) == before, 'undo: ' + differs(view(s, doc_id), before)
                code, out = run(s, command, doc_id, *args)
                assert view(s, doc_id) == expected, 'second run differs'
                tabs = wanted
            except Exception as exc:  # collected, so one run shows every kind of problem
                kind = (edit.__name__, type(exc).__name__, str(exc)[:12])
                failures.setdefault(kind, []).append('%s\n    %s' % (where, str(exc)[:600]))
                break
    report = '\n'.join('%s x%d: %s' % (k, len(v), v[0]) for k, v in sorted(failures.items()))
    assert not failures, report
    assert set(done) == {'replace', 'link', 'style', 'set-cell', 'add-row', 'delete-row',
                         'add-col', 'delete-col', 'insert', 'add-table', 'delete',
                         'apply'}, done
    assert sum(done.values()) > 500, done


def differs(got, want):
    for key in sorted(set(got) | set(want)):
        a, b = got.get(key, []), want.get(key, [])
        for i in range(max(len(a), len(b))):
            x = a[i] if i < len(a) else None
            y = b[i] if i < len(b) else None
            if x != y:
                return '%s block %d\n  got  %s\n  want %s' % (key, i, json.dumps(x)[:400],
                                                            json.dumps(y)[:400])
    return 'same'
