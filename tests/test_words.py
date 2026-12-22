# python-ok: public skill, runs on strangers' machines with no build step; plugin directories reject binaries
"""Every flag and every word that is given does something, or the command says so before it writes."""
import io
import sys

import pytest

from support import commands, dump, lines_of, new_service, run  # noqa: F401
from gdoclib import GdocError, api, md, plan, sync


def refused(*argv):
    s = new_service()
    before = dump(s)
    with pytest.raises(GdocError) as caught:
        run(s, *argv)
    assert dump(s) == before
    return caught.value.message


@pytest.mark.parametrize('argv, told', [
    (('replace', 'd', '--find', 'two week pilot', '--with', 'three week pilot', '--bold'),
     'replace does not take --bold. Format after it: gdoc.py style DOC --find "text" --bold.'),
    (('set-cell', 'd', '--table', '1', '--row', 'Payments', '--with', 'X', '--section', 'Risks'), 'set-cell does not take --section'),
    (('insert', 'd', '--md', 'x', '--all'), 'insert does not take --all'),
    (('delete-row', 'd', '--table', '1', '--row', '1', '--expect', 'Dina', '--nth', '2'), 'delete-row does not take --nth'),
    (('insert', 'd', '--md', 'x', '--after', 'Card payments', '--before', 'Wallet'), 'two places. Keep one'),
    (('insert', 'd', '--md', 'x', '--text', 'y', '--end'), 'Give --md or --text, not both'),
])
def test_a_flag_that_would_do_nothing_is_refused(argv, told):
    assert told in refused(*argv)


def test_a_wrong_name_in_an_operations_file_is_refused():
    with pytest.raises(GdocError) as caught:
        plan.normalise({'op': 'insert', 'md': 'x', 'sectoin': 'Risks'})
    assert 'insert does not take --sectoin. Did you mean section?' in caught.value.message


@pytest.mark.parametrize('command, taken', sorted(plan.TAKES.items()))
def test_every_flag_an_operation_takes_exists(command, taken):
    flags = commands.TEXT_FLAGS + commands.SWITCHES + ('rows', 'off', 'nth', 'heading', 'width')
    assert set(taken) <= set(f.replace('-', '_') for f in flags) and command in plan.OPS


def test_expect_guards_a_replacement_and_a_new_row():
    assert 'does not contain --expect "Sam"' in refused(
        'replace', 'd', '--find', 'two week pilot', '--with', 'three week pilot', '--expect', 'Sam')
    assert 'The row above the new one does not contain --expect "v9"' in refused(
        'add-row', 'd', '--table', '2', '--cells', 'v1.2|a|b', '--expect', 'v9')
    code, _ = run(new_service(), 'replace', 'd', '--find', 'two week pilot', '--with', 'three week pilot',
                  '--expect', 'Public launch')
    assert code == 0


@pytest.mark.parametrize('argv, told', [
    (('add-row', 'd', '--table', '2', '--cells', 'v1.2|16 February|New dates|by Dina'),
     '4 values for 3 columns (Version | Date | Change). The value "by Dina" has no place'),
    (('add-col', 'd', '--table', '1', '--cells', 'Due|1|2|3|4'), '5 values for 4 rows'),
])
def test_a_value_too_many_is_not_dropped(argv, told):
    assert told in refused(*argv)


def test_a_bar_inside_a_cell():
    s = new_service()
    run(s, 'add-row', 'd', '--table', '2', '--cells', 'v1.2|16 February|Yes \\| no')
    assert any('Yes | no' in line for line in lines_of(s))


@pytest.mark.parametrize('argv, told', [
    (('replace', 'd', '--find', 'two week', '--with', '**three** week'), 'Write "three", then run: gdoc.py style DOC --find "three" --bold.'),
    (('replace', 'd', '--find', 'two week', '--with', 'a [long](https://x.example/a) week'),
     'gdoc.py link DOC --find "long" --url "https://x.example/a".'),
    (('set-cell', 'd', '--table', '1', '--row', 'Payments', '--col', 'Owner', '--with', '**Sam**'), 'readers would see the marks'),
    (('add-row', 'd', '--table', '2', '--cells', 'v1.2|16 February|~~old~~ new'), '--strike'),
    (('insert', 'd', '--end', '--text', 'a **b** c'), 'Use --md instead of --text'),
])
def test_markdown_in_a_plain_field_is_refused(argv, told):
    assert told in refused(*argv)
    code, _ = run(new_service(), *(argv + ('--literal',)))
    assert code == 0


@pytest.mark.parametrize('text', ['2**3**2 = 512', 'a ** b ** c', 'f(**kwargs)', '__init__ and snake_case', 'see [1] (https://x.example)',
                                  '5 * 3 * 2', '`**` is a mark', '~20 to ~30'])
def test_ordinary_text_is_not_markdown(text):
    s = new_service()
    assert run(s, 'replace', 'd', '--find', 'two week pilot', '--with', text)[0] == 0
    assert any(text in line for line in lines_of(s))


def test_text_from_a_file_and_from_standard_input(tmp_path, monkeypatch):
    note = tmp_path / 'notes.md'
    note.write_text('## Costs\n- $5 for `pro`, "as is"\n', encoding='utf-8')
    s = new_service()
    run(s, 'insert', 'd', '--section', 'Risks', '--start', '--md', '@' + str(note))
    lines = lines_of(s)
    at = next(i for i, x in enumerate(lines) if x == 'Costs')
    assert 'Risks' in lines[at - 1] and '$5 for pro, "as is"' in lines[at + 1]

    class Stdin(object):
        buffer = io.BytesIO(b'- from a pipe\n')
    monkeypatch.setattr(sys, 'stdin', Stdin())
    run(s, 'insert', 'd', '--end', '--md', '-')
    assert any('from a pipe' in x for x in lines_of(s))
    assert 'There is no file "nope.md"' in refused('insert', 'd', '--end', '--md', '@nope.md')
    run(s, 'replace', 'd', '--find', 'two week pilot', '--with', '@dina will plan it')
    assert any('@dina will plan it' in x for x in lines_of(s))


def test_markdown_that_docs_cannot_show_is_named():
    notes = md.unshown('> said\n\n---\n\n![a](https://x.example/a.png)\n\nWord[^1]\n\n- [x] ready\n- [ ] later\n\nfine **bold** `<b>`\n')
    assert len(notes) == 2
    assert all(x in notes[0] for x in ('"> said"', '"---"', '"![a](https://x.example/a.png)"', '"[^1]"', 'gdoc.py image'))
    assert '"ready"' in notes[1] and 'later' not in notes[1]
    assert md.unshown('# A\n- b\n1. c\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\n```\n> code\n```\n5 > 3, a[1] and <3\n') == []
    code, out = run(new_service(), 'insert', 'd', '--end', '--md', '> said')
    assert code == 0 and 'NOTE Readers see this as it was typed' in out


def test_push_names_a_tick_it_cannot_send(tmp_path):
    s = new_service()
    run(s, 'insert', 'd', '--end', '--md', '- [ ] call the bank')
    path, out = tmp_path / 'd.md', io.StringIO()
    backend = api.EmulatorApi(s)
    sync.run('pull', ['d', '-o', str(path)], api=backend, out=out)
    text = path.read_text(encoding='utf-8')
    assert '- [ ] call the bank' in text
    path.write_text(text.replace('- [ ] call', '- [x] call'), encoding='utf-8')
    out = io.StringIO()
    sync.run('diff', [str(path)], api=backend, out=out)
    assert 'the API cannot tick it: "call the bank"' in out.getvalue()
