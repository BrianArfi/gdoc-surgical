# python-ok: public skill, runs on strangers' machines with no build step; plugin directories reject binaries
"""The scenarios of the 1.0 test script, against 2.0."""
import io
import os

import pytest

from support import api, commands, emulator, model, new_service, run

import gdoc_surgical
from gdoclib import ERROR, NOT_FOUND, GdocError, __version__, auth, plan

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')


# -- version guard ------------------------------------------------------------

ROWS = [['v1.0', 'x'], ['v1.1', 'y'], ['v1.2', 'z']]


def test_a_higher_version_passes():
    assert plan.check_new_version('v1.3', ROWS) is None


@pytest.mark.parametrize('bad,says', [
    ('v1.2', 'already appears'), ('v1.1', 'already appears'), ('v0.9', 'is below')])
def test_an_old_version_is_refused(bad, says):
    with pytest.raises(GdocError) as caught:
        plan.check_new_version(bad, ROWS)
    assert says in caught.value.message


@pytest.mark.parametrize('new,rows', [
    ('Draft', ROWS), ('v1.0', []), ('v1.0', [['Author', 'Notes']]), ('v2.0', [['v1.99', 'x']])])
def test_versions_that_pass(new, rows):
    assert plan.check_new_version(new, rows) is None


def test_bare_numbers_parse_as_versions():
    assert plan.parse_version('2.4') == (2, 4)


# -- append -------------------------------------------------------------------

def paragraphs(s, doc_id='d'):
    return list(model.Doc(s.doc(doc_id).get()).paragraphs())


def test_append_markdown_lines():
    s = new_service()
    before = len(paragraphs(s))
    code, _ = run(s, 'append', 'd', '--text', '## Heading\\n- a bullet\\nplain line')
    assert code == 0
    found = dict((p.body_text, p) for p in paragraphs(s))
    assert len(paragraphs(s)) >= before + 2
    assert found['Heading'].heading == 2
    assert found['a bullet'].bullet is not None
    assert not found['plain line'].heading and found['plain line'].bullet is None
    texts = [p.body_text for p in paragraphs(s)]
    at = texts.index('Heading')
    assert texts[at:at + 3] == ['Heading', 'a bullet', 'plain line']


# -- linkify ------------------------------------------------------------------

def linked(s, url):
    """The linked pieces of text that point at url."""
    out = []
    for p in paragraphs(s):
        for a, z, style, _ in p.runs:
            if style.get('link', {}).get('url') == url:
                out.append(p.text[a:z])
    return out


def phrase_service():
    s = emulator.Service()
    body = emulator.body(
        emulator.para('The Q3 Roadmap is here.'),
        emulator.para('See the Q3 Roadmap section.'),
        emulator.table([['v1.0', 'first cut'], ['v1.1', 'fixed the Q3 Roadmap link']]),
        emulator.para())
    s.add({'documentId': 'd', 'title': 'Test doc', 'comments': [],
           'tabs': [emulator.make_tab('t.0', 'Main', body)]})
    return s


def test_linkify_every_occurrence_cells_too_and_only_those_words():
    s = phrase_service()
    text = [p.body_text for p in paragraphs(s)]
    code, out = run(s, 'linkify', 'd', '--find', 'Q3 Roadmap', '--url', 'https://x.example')
    assert code == 0
    assert linked(s, 'https://x.example') == ['Q3 Roadmap'] * 3
    assert [p.body_text for p in paragraphs(s)] == text


def test_linkify_a_phrase_that_is_not_there_writes_nothing():
    s = phrase_service()
    with pytest.raises(GdocError) as caught:
        run(s, 'linkify', 'd', '--find', 'nope', '--url', 'https://x.example')
    assert caught.value.code == NOT_FOUND
    assert 'batchUpdate' not in s.calls


# -- new tables and structure -------------------------------------------------

def test_insert_table_skips_blank_cells_and_keeps_places():
    s = phrase_service()
    code, _ = run(s, 'insert-table', 'd', '--rows', 'a|b', '--rows', 'c|')
    assert code == 0
    table = model.Doc(s.doc('d').get()).tables[-1]
    values = [[''.join(p.body_text for p in c.blocks) for c in row.cells]
              for row in table.rows]
    assert values == [['a', 'b'], ['c', '']]


def test_finds_the_table_and_reads_it_as_text():
    s = phrase_service()
    code, out = run(s, 'list-tables', 'd')
    assert code == 0 and 'TABLE #0: 2x2 | header: v1.0 | first cut' in out


def test_output_ends_with_the_document_url():
    s = new_service('abc')
    code, out = run(s, 'replace', 'abc', '--find', 'two week', '--with', 'three week')
    assert out.rstrip().endswith('https://docs.google.com/document/d/abc/edit')


# -- write verification -------------------------------------------------------

class Silent(api.EmulatorApi):
    """A write that answers with something that is not a confirmation."""

    def __init__(self, service, reply):
        api.EmulatorApi.__init__(self, service)
        self.answer = reply

    def batch_update(self, doc_id, requests, write_control):
        return self.answer


@pytest.mark.parametrize('reply', [None, {}, '', {'replies': []}])
@pytest.mark.parametrize('extra', [[], ['--no-verify']])
def test_an_unconfirmed_write_is_a_failure(reply, extra, doc_id):
    s = new_service(doc_id)
    with pytest.raises(GdocError) as caught:
        commands.run('replace', [doc_id, '--find', 'two week', '--with', 'x'] + extra,
                     api=Silent(s, reply), out=io.StringIO())
    assert caught.value.code == ERROR


# -- arguments ----------------------------------------------------------------

@pytest.mark.parametrize('command,argv', [
    ('delete-row', ['--table', '0', '--row', '2']),            # no --expect
    ('delete-row', ['--expect', 'y']),                         # no --row
    ('set-cell', ['--with', 'y']),                             # no --row
    ('replace', ['--find', 'refund']),                         # no --with
    ('linkify', ['--find', 'refund']),                         # no --url
    ('insert-row', []),                                        # no --cells
])
def test_missing_arguments_are_refused(command, argv):
    s = new_service()
    with pytest.raises(GdocError) as caught:
        run(s, command, '--id', 'd', *argv)
    assert caught.value.code == NOT_FOUND
    assert 'batchUpdate' not in s.calls


def test_read_without_a_document_is_refused():
    from gdoclib import cli
    with pytest.raises(GdocError) as caught:
        cli.run('read', [])
    assert caught.value.code == NOT_FOUND


def test_an_empty_with_is_a_real_value():
    s = new_service()
    code, _ = run(s, 'set-cell', '--id', 'd', '--table', '0', '--row', '1', '--col', '2',
                  '--with', '')
    assert code == 0


# -- tokens -------------------------------------------------------------------

def parsed(*argv):
    return commands.build_parser('replace').parse_args(list(argv))


def test_a_named_account_has_its_own_token_file(monkeypatch):
    monkeypatch.delenv('GDOC_SURGICAL_TOKEN', raising=False)
    monkeypatch.delenv('GDOC_SURGICAL_HOME', raising=False)
    path = auth.token_path(parsed('x', '--account', 'work'))
    assert path.endswith(os.path.join('gdoc-surgical', 'work.json'))


def test_token_flag_wins_over_account():
    assert auth.token_path(parsed('x', '--account', 'w', '--token', 't.json')) == 't.json'


# -- version and changelog ----------------------------------------------------

def test_newest_changelog_release_matches_the_version():
    with open(os.path.join(ROOT, 'CHANGELOG.md'), encoding='utf-8') as f:
        heads = [line for line in f.read().splitlines()
                 if line.startswith('## [') and not line.startswith('## [Unreleased]')]
    assert heads[0].startswith('## [%s]' % __version__)


def test_changelog_list_and_full(capsys):
    assert gdoc_surgical.main(['--changelog']) == 0
    assert '1.0.0' in capsys.readouterr().out
    assert gdoc_surgical.main(['--changelog', 'full']) == 0
    assert capsys.readouterr().out.startswith('# Changelog')
