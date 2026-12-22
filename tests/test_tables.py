# python-ok: public skill, runs on strangers' machines with no build step; plugin directories reject binaries
"""Table arithmetic (every row and column position, merged cells, several and
nested tables) and the harder undo cases."""

import pytest

from support import dump, emulator, model, run
from gdoclib import GdocError

WIDTH, HEIGHT = 3, 3


def make(*blocks):
    s = emulator.Service()
    s.add({'documentId': 'd', 'title': 'T',
           'tabs': [emulator.make_tab('t.0', 'Main', emulator.body(*blocks))]})
    return s


def labels(name, rows=HEIGHT, cols=WIDTH):
    return [['%s%dx%d' % (name, r, c) for c in range(cols)] for r in range(rows)]


def three_tables(doc_id):
    s = make(emulator.para('intro'), emulator.table(labels('a')), emulator.para('between'),
             emulator.table(labels('b')), emulator.para('more'),
             emulator.table(labels('c')), emulator.para('end'))
    s.docs[doc_id] = s.docs.pop('d')
    s.docs[doc_id].data['documentId'] = doc_id
    return s


def all_tables(s, doc_id):
    return model.Doc(s.doc(doc_id).get()).tables


def grid(s, doc_id, n):
    return [[c.text for c in row.cells] for row in all_tables(s, doc_id)[n].rows]


def check(s, doc_id, wanted):
    assert [grid(s, doc_id, n) for n in range(len(wanted))] == wanted


def cases():
    for table in range(3):
        for i in range(HEIGHT):
            yield 'add-row', table, i
            yield 'delete-row', table, i
        for i in range(WIDTH):
            yield 'add-col', table, i
            yield 'delete-col', table, i


@pytest.mark.parametrize('command,table,i', list(cases()))
def test_every_row_and_column_position(command, table, i, doc_id):
    s = three_tables(doc_id)
    before = dump(s, doc_id)
    wanted = [labels(n) for n in 'abc']
    rows = wanted[table]
    new = ['n0', 'n1', 'n2']
    argv = ['--table', str(table)]
    if command == 'add-row':
        rows.insert(i + 1, list(new))
        argv += ['--row', str(i), '--cells', '|'.join(new)]
    elif command == 'add-col':
        for row, v in zip(rows, new):
            row.insert(i + 1, v)
        argv += ['--col', str(i), '--cells', '|'.join(new)]
    elif command == 'delete-row':
        argv += ['--row', str(i), '--expect', rows[i][0]]
        del rows[i]
    else:
        argv += ['--col', str(i), '--expect', rows[0][i]]
        for row in rows:
            del row[i]
    code, out = run(s, command, doc_id, *argv)
    assert code == 0 and '(verified' in out, out
    check(s, doc_id, wanted)
    # the indexes after the change are still right: write into the last cell of
    # the changed table and of the last table
    for n in (table, 2):
        r, c = len(wanted[n]) - 1, len(wanted[n][0]) - 1
        wanted[n][r][c] = 'last%d' % n
        run(s, 'set-cell', doc_id, '--table', str(n), '--row', str(r), '--col', str(c),
            '--with', 'last%d' % n)
        check(s, doc_id, wanted)
        if table == 2:
            break
    for _ in range(2 if table == 2 else 3):
        code, out = run(s, 'undo', doc_id)
        assert code == 0 and '(verified' in out, out
    assert dump(s, doc_id) == before


def merged_table(doc_id):
    items = emulator.table(labels('m'))
    next(it for it in items if it[0] == 'C')[1]['columnSpan'] = 2
    s = make(emulator.para('intro'), items, emulator.para('end'))
    s.docs[doc_id] = s.docs.pop('d')
    s.docs[doc_id].data['documentId'] = doc_id
    return s


@pytest.mark.parametrize('command,argv', [
    ('add-row', ['--row', '1', '--cells', 'x|y|z']),
    ('add-col', ['--col', '1', '--cells', 'x|y|z']),
    ('delete-row', ['--row', '1', '--expect', 'm1x0']),
    ('delete-col', ['--col', '1', '--expect', 'm0x1'])])
def test_merged_table_keeps_its_rows_and_columns(command, argv, doc_id):
    s = merged_table(doc_id)
    before = dump(s, doc_id)
    with pytest.raises(GdocError) as caught:
        run(s, command, doc_id, '--table', '0', *argv)
    assert 'merged cells' in caught.value.message
    assert dump(s, doc_id) == before


def test_merged_table_cells_can_be_written_and_undone(doc_id):
    s = merged_table(doc_id)
    before = dump(s, doc_id)
    run(s, 'set-cell', doc_id, '--table', '0', '--row', '2', '--col', '2', '--with', 'new')
    assert grid(s, doc_id, 0)[2] == ['m2x0', 'm2x1', 'new']
    run(s, 'undo', doc_id)
    assert dump(s, doc_id) == before


def test_column_undo_is_refused_when_cells_were_merged_since(doc_id):
    s = three_tables(doc_id)
    run(s, 'delete-col', doc_id, '--table', '0', '--col', '1', '--expect', 'a0x1')
    items = s.docs[doc_id].tab(None)['segments']['']['items']
    next(it for it in items if it[0] == 'C')[1]['columnSpan'] = 2
    after = dump(s, doc_id)
    with pytest.raises(GdocError) as caught:
        run(s, 'undo', doc_id)
    assert 'merged cells' in caught.value.message
    assert dump(s, doc_id) == after


def nested(doc_id):
    inner = emulator.table(labels('in', 2, 2))
    cell = [emulator.para('over'), inner, emulator.para('under')]
    s = make(emulator.para('intro'), emulator.table([['o0x0', cell], ['o1x0', 'o1x1']]),
             emulator.para('end'))
    s.docs[doc_id] = s.docs.pop('d')
    s.docs[doc_id].data['documentId'] = doc_id
    return s


def test_table_inside_a_cell(doc_id):
    s = nested(doc_id)
    before = dump(s, doc_id)
    assert len(all_tables(s, doc_id)) == 1   # only the outer table has a number
    run(s, 'replace', doc_id, '--find', 'in1x1', '--with', 'deep down')
    assert 'deep down' in lines(s, doc_id)
    run(s, 'set-cell', doc_id, '--table', '0', '--row', '1', '--col', '1', '--with', 'below')
    assert grid(s, doc_id, 0)[1] == ['o1x0', 'below']
    run(s, 'add-row', doc_id, '--table', '0', '--row', '0', '--cells', 'p|q')
    assert grid(s, doc_id, 0)[1] == ['p', 'q']
    assert grid(s, doc_id, 0)[2] == ['o1x0', 'below']
    for _ in range(3):
        run(s, 'undo', doc_id)
    assert dump(s, doc_id) == before


def test_a_cell_that_holds_a_table_is_not_overwritten(doc_id):
    s = nested(doc_id)
    before = dump(s, doc_id)
    outer = 0
    with pytest.raises(GdocError) as caught:
        run(s, 'set-cell', doc_id, '--table', str(outer), '--row', '0', '--col', '1',
            '--with', 'x')
    assert 'holds a table' in caught.value.message
    assert dump(s, doc_id) == before


def test_undo_does_not_pretend_to_recreate_a_nested_table(doc_id):
    s = nested(doc_id)
    outer = 0
    run(s, 'delete-row', doc_id, '--table', str(outer), '--row', '0', '--expect', 'o0x0')
    after = dump(s, doc_id)
    with pytest.raises(GdocError) as caught:
        run(s, 'undo', doc_id)
    assert 'table inside a table' in caught.value.message
    assert dump(s, doc_id) == after


def lines(s, doc_id):
    return [p.body_text for p in model.Doc(s.doc(doc_id).get()).paragraphs()]


@pytest.mark.parametrize('find,new,wanted', [
    ('one two', 'one\ntwo', ['one', 'two three', 'four', 'last']),
    ('three\nfour', 'three and four', ['one two three and four', 'last']),
])
def test_undo_of_a_replace_that_splits_or_joins_paragraphs(find, new, wanted, doc_id):
    s = make(emulator.para('one two three'), emulator.para('four'), emulator.para('last'))
    s.docs[doc_id] = s.docs.pop('d')
    s.docs[doc_id].data['documentId'] = doc_id
    before = dump(s, doc_id)
    run(s, 'replace', doc_id, '--find', find, '--with', new)
    assert lines(s, doc_id) == wanted
    code, out = run(s, 'undo', doc_id)
    assert code == 0 and '(verified' in out, out
    assert dump(s, doc_id) == before


def test_undo_of_a_cell_with_several_lines(doc_id):
    s = three_tables(doc_id)
    before = dump(s, doc_id)
    run(s, 'set-cell', doc_id, '--table', '1', '--row', '1', '--col', '1',
        '--with', 'first\nsecond\nthird')
    after = dump(s, doc_id)
    assert grid(s, doc_id, 1)[1][1].split('\n') == ['first', 'second', 'third']
    run(s, 'undo', doc_id)
    assert dump(s, doc_id) == before
    run(s, 'set-cell', doc_id, '--table', '1', '--row', '1', '--col', '1',
        '--with', 'first\nsecond\nthird')
    assert dump(s, doc_id) == after
    run(s, 'set-cell', doc_id, '--table', '1', '--row', '1', '--col', '1', '--with', 'one')
    run(s, 'undo', doc_id)
    assert dump(s, doc_id) == after


def test_undo_after_a_write_that_was_not_read_back(doc_id):
    s = three_tables(doc_id)
    before = dump(s, doc_id)
    code, out = run(s, 'add-row', doc_id, '--table', '0', '--row', '0', '--cells', 'x|y|z',
                    '--no-verify')
    assert code == 0 and 'not verified' in out, out
    code, out = run(s, 'undo', doc_id)
    assert code == 0, out
    assert dump(s, doc_id) == before
