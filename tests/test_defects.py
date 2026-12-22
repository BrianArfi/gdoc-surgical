# python-ok: public skill, runs on strangers' machines with no build step; plugin directories reject binaries
"""The nine defects of 1.0.0: the same scenario on the frozen old script and on 2.0."""
import argparse
import importlib.util
import io
import os

import pytest

from support import dump, lines_of, new_service, run
from gdoclib import GdocError, api, cli, emulator, model

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location(
    'gdoc_surgical_v1', os.path.join(HERE, 'fixtures', 'gdoc_surgical_v1.py'))
v1 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(v1)


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(v1.time, 'sleep', lambda s: None)


def old(s, command, **kw):
    args = argparse.Namespace(id='d', match_case=False, table=0, row=-1, col=0, expect=None,
                              allow_version_regression=False)
    for k, v in kw.items():
        setattr(args, k.rstrip('_'), v)
    return v1.COMMANDS[command](s, args)


def read_all(s):
    out = io.StringIO()
    assert cli.run('read', ['d', '--all'], api=api.EmulatorApi(s), out=out) == 0
    return out.getvalue()


def custom(*blocks):
    s = emulator.Service()
    s.add({'documentId': 'd', 'title': 'T',
           'tabs': [emulator.make_tab('t.0', 'Main', emulator.body(*blocks))]})
    return s


def linked(s):
    doc = model.Doc(s.doc('d').get())
    return [p.text[a:z] for p in doc.paragraphs() for a, z, style, _ in p.runs if 'link' in style]


def bold(s):
    doc = model.Doc(s.doc('d').get())
    return ''.join(p.text[a:z] for p in doc.paragraphs() for a, z, style, _ in p.runs
                   if style.get('bold'))


def tab_dump(s):
    return dict((str(k), v) for k, v in dump(s).items())


def test_1_tabs_are_read_and_not_silently_changed(capsys):
    s = new_service()
    old(s, 'read')
    assert 'Week one' not in capsys.readouterr().out
    before = tab_dump(s)
    old(s, 'replace', find='5 March', with_='9 March')
    assert 'in table cells' in capsys.readouterr().out
    changed = [k for k, v in tab_dump(s).items() if v != before[k]]
    assert any('t.rollout' in k for k in changed)   # it wrote into a tab it never read

    s = new_service()
    assert 'Week one' in read_all(s)
    before = tab_dump(s)
    code, out = run(s, 'replace', 'd', '--tab', 'Rollout', '--find', '5 March', '--with', '9 March')
    assert code == 0, out
    changed = [k for k, v in tab_dump(s).items() if v != before[k]]
    assert len(changed) == 1 and 't.rollout' in changed[0]


def someone_types(doc):
    doc.batch_update([{'insertText': {'location': {'index': 1}, 'text': 'NEW WORDS '}}], None)


def test_2_a_write_after_someone_else_typed():
    s = new_service()
    s.before_write.append(someone_types)
    try:
        old(s, 'set-cell', table=0, row=2, col=2, with_='Lee')
    except Exception:
        pass
    wrong = [r.texts for r in model.Doc(s.get('d')).tables[0].rows]
    assert wrong[2] != ['Pilot', '19 February', 'Lee']

    s = new_service()
    s.before_write.append(someone_types)
    code, out = run(s, 'set-cell', 'd', '--table', '0', '--row', 'Pilot', '--col', 'Owner',
                    '--with', 'Lee')
    assert code == 0, out
    assert [r.texts for r in model.Doc(s.get('d')).tables[0].rows][2] == \
        ['Pilot', '19 February', 'Lee']
    assert any(line.startswith('NEW WORDS ') for line in lines_of(s))


CHIP = {'person': {'personId': 'p', 'personProperties': {'name': 'Ana', 'email': 'a@example.com'}}}


@pytest.mark.parametrize('text', [
    'Launch \U0001f680\U0001f680 follows the plan here.',                  # defect 3
    [('Owner ', {}), (CHIP, {}), (' follows the plan here.', {})],        # defect 4
], ids=['3-utf16', '4-smart-chip'])
def test_3_and_4_the_right_letters_are_linked(text):
    s = custom(emulator.para(text))
    old(s, 'linkify', find='plan', url='https://example.com/p')
    assert linked(s) != ['plan']

    s = custom(emulator.para(text))
    code, out = run(s, 'linkify', 'd', '--find', 'plan', '--url', 'https://example.com/p')
    assert code == 0, out
    assert linked(s) == ['plan']


def fail(doc):
    raise emulator.EmuError(500, 'the network went away')


def test_5_no_empty_row_stays_behind():
    s = new_service()
    s.before_write.extend([lambda d: None, fail])
    with pytest.raises(emulator.EmuError):
        old(s, 'insert-row', table=0, cells='Beta|26 February|Ira')
    assert ['', '', ''] in [r.texts for r in model.Doc(s.get('d')).tables[0].rows]

    s = new_service()
    s.before_write.extend([lambda d: None, fail])      # a second write would fail
    code, out = run(s, 'add-row', 'd', '--table', '0', '--cells', 'Beta|26 February|Ira')
    assert code == 0, out
    assert s.calls.count('batchUpdate') == 1
    rows = [r.texts for r in model.Doc(s.get('d')).tables[0].rows]
    assert rows[-1] == ['Beta', '26 February', 'Ira'] and ['', '', ''] not in rows


def test_6_headers_footers_and_footnotes_are_visible(capsys):
    hidden = ('draft for review', 'Internal', 'Version of 2 February')
    old(new_service(), 'read')
    seen = capsys.readouterr().out
    assert not any(h in seen for h in hidden)
    out = read_all(new_service())
    assert all(h in out for h in hidden), out


def test_7_several_matches_need_a_choice():
    blocks = (emulator.para('Open the box.'), emulator.para('Open the door.'))
    s = custom(*blocks)
    assert old(s, 'replace', find='Open', with_='Shut') == 0
    assert lines_of(s) == ['Shut the box.', 'Shut the door.']

    s = custom(*blocks)
    try:
        code, out = run(s, 'replace', 'd', '--find', 'Open', '--with', 'Shut')
    except GdocError as exc:
        code = exc.code
    assert code == 3
    assert lines_of(s) == ['Open the box.', 'Open the door.']


def test_8_bold_inside_a_replaced_sentence_survives():
    sentence = [('Shoppers can ask for a ', {}), ('refund', {'bold': True}),
                (' from the order page.', {})]
    find = 'Shoppers can ask for a refund from the order page.'
    new = 'Shoppers can ask for a refund from the order screen.'
    s = custom(emulator.para(sentence))
    old(s, 'replace', find=find, with_=new)
    assert lines_of(s) == [new] and bold(s) == ''

    s = custom(emulator.para(sentence))
    code, out = run(s, 'replace', 'd', '--find', find, '--with', new)
    assert code == 0, out
    assert lines_of(s) == [new] and bold(s) == 'refund'


def test_9_curly_quotes_and_nbsp_still_match():
    block = emulator.para('We ship \u201cas\u00a0is\u201d today.')
    s = custom(block)
    assert old(s, 'replace', find='"as is"', with_='as new') == 2

    s = custom(block)
    code, out = run(s, 'replace', 'd', '--find', '"as is"', '--with', 'as new')
    assert code == 0, out
    # only the words that differ change, so the non-breaking space stays as it was
    assert lines_of(s) == ['We ship as\u00a0new today.']
