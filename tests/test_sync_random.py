# python-ok: public skill, runs on strangers' machines with no build step; plugin directories reject binaries
"""100 random documents, random edits in the file and live, fixed seed."""
import io
import random

from support import api, emulator, model, run

from gdoclib import sync

SEED = 7


def call(s, command, *argv):
    out = io.StringIO()
    code = sync.run(command, [str(a) for a in argv], api=api.EmulatorApi(s), out=out)
    return code, out.getvalue()


class Words(object):
    def __init__(self):
        self.n = 0

    def __call__(self):
        self.n += 1
        return 'w%04d' % self.n


def make(rng, word):
    """[block]: ('p', prefix, text) or ('t', [[cell]])."""
    out = []
    for _ in range(rng.randint(6, 12)):
        if rng.random() < 0.2:
            out.append(('t', [[word(), word(), word()] for _ in range(rng.randint(2, 4))]))
            out.append(('p', '', '%s %s' % (word(), word())))
        else:
            out.append(('p', rng.choice(['', '', '# ', '## ', '- ']),
                        ' '.join(word() for _ in range(rng.randint(2, 6)))))
    return out


def build(blocks):
    items = []
    for b in blocks:
        if b[0] == 't':
            items.append(emulator.table(b[1]))
        else:
            named = {'# ': 'HEADING_1', '## ': 'HEADING_2'}.get(b[1], 'NORMAL_TEXT')
            bullet = {'listId': 'l'} if b[1] == '- ' else None
            items.append(emulator.para(b[2], named, bullet=bullet))
    tab = emulator.make_tab('t.0', 'T', emulator.body(*items))
    tab['lists'] = {'l': {'listProperties': {
        'nestingLevels': [emulator.LIST_GLYPHS['bullet']] * 9}}}
    return tab


def seen(s, doc_id):
    """Every block of the live document as (kind, style or None, text or rows)."""
    doc = model.Doc(s.doc(doc_id).get())
    out = []
    for b in doc.tabs[0].body.blocks:
        if isinstance(b, model.Table):
            out.append(('t', tuple(tuple(c.text for c in r.cells) for r in b.rows)))
        elif b.body_text:
            prefix = '- ' if b.bullet is not None else {
                'HEADING_1': '# ', 'HEADING_2': '## '}.get(b.named, '')
            out.append(('p', prefix, b.body_text))
    return out


def text_of(block):
    if block[0] == 't':
        return ' '.join(c for r in block[1] for c in r)
    return block[2]


def mine_edits(rng, word, path, blocks):
    """Edit the file. Returns the words that must arrive or be in a conflict,
    the words that must be gone, and the indexes of the blocks touched."""
    text = path.read_text(encoding='utf-8')
    wanted, gone, touched = [], [], set()
    for i in rng.sample(range(len(blocks)), rng.randint(1, 3)):
        b = blocks[i]
        kind = rng.choice(['change', 'change', 'insert', 'delete'])
        new = word()
        if b[0] == 't':
            row = rng.randrange(len(b[1]))
            line = '| %s |' % ' | '.join(b[1][row])
            old = b[1][row][rng.randrange(3)]
            if kind == 'change':
                text = text.replace(old, new)
                gone.append((old, i))
            elif kind == 'insert' or row == 0:
                sep = '\n| --- | --- | --- |' if row == 0 else ''
                text = text.replace(line + sep, '%s%s\n| %s | a | b |' % (line, sep, new))
            else:
                text = text.replace(line + '\n', '', 1)
                gone.extend((c, i) for c in b[1][row])
                new = None
        else:
            first = b[2].split()[0]
            if kind == 'change':
                text = text.replace(first, new, 1)
                gone.append((first, i))
            elif kind == 'insert':
                at = text.index(b[2])
                at = text.rfind('\n', 0, at) + 1
                text = text[:at] + new + '\n\n' + text[at:]
            else:
                line = b[1] + b[2]
                text = text.replace(line + '\n', '', 1)
                gone.extend((w, i) for w in b[2].split())
                new = None
        if new:
            wanted.append(new)
        if kind != 'insert' or b[0] == 't':
            touched.add(i)
    path.write_text(text, encoding='utf-8')
    return wanted, gone, touched


def live_edits(rng, word, s, doc_id, blocks):
    theirs, touched = [], set()
    for i in rng.sample(range(len(blocks)), rng.randint(0, 2)):
        b = blocks[i]
        old = (b[1][rng.randrange(len(b[1]))][rng.randrange(3)] if b[0] == 't'
               else b[2].split()[-1])
        new = word()
        assert run(s, 'replace', doc_id, '--find', old, '--with', new)[0] == 0
        theirs.append(new)
        touched.add(i)
    return theirs, touched


def test_random_merges(tmp_path):
    rng, word = random.Random(SEED), Words()
    conflicts = 0
    for case in range(100):
        doc_id = 'rnd%d' % case
        blocks = make(rng, word)
        s = emulator.Service()
        s.add({'documentId': doc_id, 'title': 'R', 'tabs': [build(blocks)]})
        path = tmp_path / ('%d.md' % case)
        call(s, 'pull', doc_id, '-o', path)
        start = seen(s, doc_id)
        assert len(start) == len(blocks), case
        wanted, gone, mine_touched = mine_edits(rng, word, path, blocks)
        theirs, live_touched = live_edits(rng, word, s, doc_id, blocks)
        live = seen(s, doc_id)
        code, out = call(s, 'push', path, '--allow-delete')
        assert code in (0, 4) and 'differs' not in out, (case, out)
        after = seen(s, doc_id)
        every = ' '.join(text_of(b) for b in after)
        file_text = path.read_text(encoding='utf-8')
        # blocks I did not touch are exactly as they were live
        for i, block in enumerate(live):
            if i not in mine_touched:
                assert block in after, (case, 'untouched', block, out)
        # their words are never lost
        for w in theirs:
            assert w in every, (case, 'theirs', w, out)
        # my words arrived, or are in the file under a conflict comment
        for w in wanted:
            assert w in every or (code == 4 and w in file_text), (case, 'mine', w, out)
        for w, i in gone:
            assert w not in every or i in live_touched, (case, 'still there', w, out)
        if code == 4:
            conflicts += 1
            assert '<!-- conflict:' in file_text and live_touched & mine_touched, (case, out)
        else:
            assert call(s, 'diff', path)[1] == 'No changes to push.\n', case
    assert conflicts > 5
