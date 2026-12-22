# python-ok: public skill, runs on strangers' machines with no build step; plugin directories reject binaries
"""Every write command on the emulator sample, the safety rules and the revision guard."""
import io
import json

import pytest

from support import dump, lines_of, new_service, run, service_text
from gdoclib import GdocError, model

# (command, arguments, lines that must be there after, lines that must be gone)
WRITES = [
    ('replace', ['--find', 'two week pilot', '--with', 'three week pilot'],
     ['Public launch is planned for 5 March \U0001f680 after a three week pilot.'], []),
    ('link', ['--find', 'order page', '--url', 'https://example.com/orders'], [], []),
    ('style', ['--find', 'order page', '--bold'], [], []),
    ('set-cell', ['--table', '0', '--row', 'Pilot', '--col', 'Owner', '--with', 'Lee'],
     ['Lee'], []),
    ('add-row', ['--table', '0', '--row', 'Pilot', '--cells', 'Beta|26 February|Ira'],
     ['Beta', '26 February', 'Ira'], []),
    ('delete-row', ['--table', '1', '--row', 'Fraud checks', '--expect', 'Fraud'],
     [], ['Fraud checks']),
    ('add-col', ['--table', '1', '--cells', 'Due|1 March|2 March|3 March'],
     ['Due', '1 March', '3 March'], []),
    ('delete-col', ['--table', '1', '--col', 'Owner', '--expect', 'Dina'], [], ['Lee']),
    ('add-table', ['--after', 'gets a reference number', '--rows', 'Key|Value', '--rows', 'a|1'],
     ['Key', 'Value', 'a', '1'], []),
    ('insert', ['--section', 'Flow', '--md', '## Limits\n\n- one per order\n- two per month'],
     ['Limits', 'one per order', 'two per month'], []),
    ('delete', ['--paragraph', 'Wallet balance', '--expect', 'Wallet'], [], ['Wallet balance']),
    ('delete', ['--section', 'Risks', '--expect', 'Payments'], [], ['Risks', 'Fraud checks']),
    ('image', ['--after', 'gets a reference number', '--url', 'https://example.com/a.png'],
     [], []),
    ('linkify', ['--find', '5 March', '--url', 'https://example.com/date'], [], []),
    ('insert-row', ['--table', '2', '--cells', 'v1.2|16 February|Third'], ['v1.2', 'Third'], []),
    ('insert-table', ['--end', '--md', '| A | B |\n| --- | --- |\n| x | y |'],
     ['A', 'B', 'x', 'y'], []),
    ('append', ['--text', '## Appendix\n- a note'], ['Appendix', 'a note'], []),
]


@pytest.mark.parametrize('command,argv,added,gone', WRITES,
                         ids=['%d-%s' % (i, w[0]) for i, w in enumerate(WRITES)])
def test_every_write_command(command, argv, added, gone):
    s = new_service()
    before = dump(s)
    code, out = run(s, command, 'd', *argv)
    assert code == 0, out
    assert out.startswith('OK ') and 'verified' in out and 'not verified' not in out, out
    after = dump(s)
    assert after != before
    lines = lines_of(s)
    for line in added:
        assert line in lines, line
    for line in gone:
        assert line not in lines, line


def test_apply_runs_all_operations_in_one_write(tmp_path):
    ops = [{'op': 'replace', 'find': 'two week', 'with': 'three week'},
           {'op': 'set-cell', 'table': 0, 'row': 'Pilot', 'col': 'Owner', 'with': 'Lee'},
           {'op': 'append', 'text': 'The end.'}]
    path = tmp_path / 'ops.json'
    path.write_text(json.dumps(ops), encoding='utf-8')
    s = new_service()
    code, out = run(s, 'apply', 'd', str(path))
    assert code == 0 and '3 edits' in out, out
    assert s.calls.count('batchUpdate') == 1
    text = service_text(s)
    assert 'three week' in text and 'The end.' in text


def test_list_tables():
    code, out = run(new_service(), 'list-tables', 'd')
    assert code == 0 and out.count('TABLE #') == 3 and 'Version | Date | Change' in out


def grid(s, n):
    return [r.texts for r in model.Doc(s.get('d')).tables[n].rows]


def body(s):
    return [(p.named, p.list_kind if p.bullet is not None else None, p.body_text)
            for p in model.Doc(s.get('d')).tabs[0].body.blocks if isinstance(p, model.Para)]


def test_rows_and_columns_land_in_the_right_cells():
    s = new_service()
    run(s, 'add-row', 'd', '--table', '0', '--row', 'Pilot', '--cells', 'Beta|26 February|Ira')
    assert grid(s, 0)[2:4] == [['Pilot', '19 February', 'Dina'], ['Beta', '26 February', 'Ira']]
    run(s, 'add-col', 'd', '--table', '1', '--col', 'Risk', '--cells', 'Due|1|2|3')
    assert grid(s, 1) == [['Risk', 'Due', 'Owner', 'Status'], ['Payments', '1', 'Dina', 'Open'],
                          ['Fraud checks', '2', 'Sam', 'Open'],
                          ['Support load', '3', 'Lee', 'Watching']]
    run(s, 'delete-col', 'd', '--table', '1', '--col', 'Due', '--expect', 'Due')
    run(s, 'delete-row', 'd', '--table', '1', '--row', '2', '--expect', 'Fraud')
    assert grid(s, 1) == [['Risk', 'Owner', 'Status'], ['Payments', 'Dina', 'Open'],
                          ['Support load', 'Lee', 'Watching']]


def test_markdown_lands_between_bullets_with_its_own_styles():
    s = new_service()
    run(s, 'insert', 'd', '--after', 'Card payments', '--md',
        '- Gift cards\n\n## Limits\n\n1. one')
    at = body(s).index(('NORMAL_TEXT', 'bullet', 'Card payments'))
    assert body(s)[at + 1:at + 5] == [
        ('NORMAL_TEXT', 'bullet', 'Gift cards'), ('HEADING_2', None, 'Limits'),
        ('NORMAL_TEXT', 'number', 'one'), ('NORMAL_TEXT', 'bullet', 'Wallet balance')]


def test_replace_can_split_and_join_paragraphs():
    s = new_service()
    run(s, 'replace', 'd', '--find', 'Card payments\nWallet balance', '--with',
        'Cards\nWallet\nPoints')
    assert [x[1:] for x in body(s) if x[1]][:3] == [
        ('bullet', 'Cards'), ('bullet', 'Wallet'), ('bullet', 'Points')]
    run(s, 'replace', 'd', '--find', 'Scope\nCards', '--with', 'Scope: cards')
    assert ('HEADING_2', None, 'Scope: cards') in body(s)


def test_header_footer_and_child_tab():
    s = new_service()
    run(s, 'replace', 'd', '--find', 'Internal', '--with', 'Public')
    run(s, 'insert', 'd', '--tab', 't.notes', '--end', '--text', 'New question')
    assert 'Public' in lines_of(s) and 'Internal' not in lines_of(s)
    notes = model.Doc(s.get('d')).tab('t.notes').body.blocks
    assert notes[-1].body_text == 'New question'


def test_style_flags():
    s = new_service()
    run(s, 'style', 'd', '--find', 'order page', '--bold', '--color', 'red', '--code')
    style = styled(runs_of(s, 'order page'), 'order page')
    assert style['bold'] and 'foregroundColor' in style and 'weightedFontFamily' in style
    run(s, 'style', 'd', '--find', 'order page', '--off', 'bold')
    assert not styled(runs_of(s, 'order page'), 'order page').get('bold')
    run(s, 'style', 'd', '--find', 'order page', '--clear')
    assert 'foregroundColor' not in styled(runs_of(s, 'order page'), 'order page')


# -- places ---------------------------------------------------------------------

def test_several_matches_exit_3_and_nothing_is_written():
    s = new_service()
    with pytest.raises(GdocError) as err:
        run(s, 'replace', 'd', '--find', '5 March', '--with', '6 March')
    assert err.value.code == 3 and '3 places' in err.value.message
    assert 'batchUpdate' not in s.calls


def test_all_and_nth():
    s = new_service()
    run(s, 'replace', 'd', '--find', '5 March', '--with', '6 March', '--all')
    assert not model.find(model.Doc(s.get('d')), '5 March')
    s = new_service()
    run(s, 'replace', 'd', '--find', '5 March', '--with', '6 March', '--nth', '2')
    assert len(model.find(model.Doc(s.get('d')), '5 March')) == 2


def test_nothing_matches_exit_2_with_the_closest_passages():
    s = new_service()
    with pytest.raises(GdocError) as err:
        run(s, 'replace', 'd', '--find', 'Public lanch is planed', '--with', 'x')
    assert err.value.code == 2
    assert 'Closest:' in err.value.message and 'Public launch is planned' in err.value.message
    assert 'batchUpdate' not in s.calls


@pytest.mark.parametrize('command,argv,added,gone', WRITES,
                         ids=['%d-%s' % (i, w[0]) for i, w in enumerate(WRITES)])
def test_dry_run_sends_nothing(command, argv, added, gone):
    s = new_service()
    before = dump(s)
    code, out = run(s, command, 'd', *(argv + ['--dry-run']))
    assert code == 0 and out.startswith('DRY RUN'), out
    assert 'batchUpdate' not in s.calls and dump(s) == before


# -- someone else is typing -------------------------------------------------------

def other(*requests):
    """A write by somebody else, run between our read and our write."""
    return lambda doc: doc.batch_update(list(requests))


def typed(text, index=1, tab='t.0'):
    return {'insertText': {'location': {'index': index, 'tabId': tab}, 'text': text}}


def test_stale_revision_replans_on_the_new_document():
    s = new_service()
    s.before_write.append(other(typed('NEW: ')))
    code, out = run(s, 'replace', 'd', '--find', 'two week', '--with', 'three week')
    assert code == 0 and 'verified' in out, out
    assert s.calls.count('batchUpdate') == 2
    lines = lines_of(s)
    assert 'NEW: Refunds for Lumen Shop' in lines
    assert 'Public launch is planned for 5 March \U0001f680 after a three week pilot.' in lines


def test_stale_revision_when_the_target_is_gone():
    s = new_service()
    doc = model.Doc(s.get('d'))
    m = model.find(doc, 'two week')[0]
    s.before_write.append(other({'deleteContentRange': {'range': m.flow.seg.range(
        m.flow.index(m.start), m.flow.index(m.end))}}))
    with pytest.raises(GdocError) as err:
        run(s, 'replace', 'd', '--find', 'two week', '--with', 'three week')
    assert err.value.code == 2 and 'changed while writing' in err.value.message
    assert 'three week' not in service_text(s)


def test_stale_revision_when_a_table_number_now_means_another_table():
    s = new_service()
    s.before_write.append(other({'insertTable': {'location': {'index': 1, 'tabId': 't.0'},
                                                 'rows': 4, 'columns': 3}}))
    with pytest.raises(GdocError) as err:
        run(s, 'set-cell', 'd', '--table', '0', '--row', '2', '--col', '2', '--with', 'Lee')
    assert err.value.code in (2, 4) and 'nothing written' in err.value.message.lower()
    assert s.calls.count('batchUpdate') == 1
    assert lines_of(s).count('Lee') == 1


def test_document_that_keeps_changing_is_merged_by_google():
    s = new_service()
    s.before_write.extend(other(typed('%d ' % i)) for i in range(3))
    code, out = run(s, 'replace', 'd', '--find', 'two week', '--with', 'three week')
    assert code == 0 and 'targetRevisionId' in out, out
    assert s.calls.count('batchUpdate') == 4
    lines = lines_of(s)
    assert '2 1 0 Refunds for Lumen Shop' in lines
    assert 'Public launch is planned for 5 March \U0001f680 after a three week pilot.' in lines


def test_merged_write_lands_in_the_right_place_when_text_moves_under_it():
    s = new_service()
    s.before_write.extend(other(typed('abc ')) for _ in range(3))
    s.before_write.append(other(typed('later ')))
    code, out = run(s, 'replace', 'd', '--find', 'two week', '--with', 'three week')
    assert code == 0, out
    lines = lines_of(s)
    assert 'later abc abc abc Refunds for Lumen Shop' in lines
    assert 'Public launch is planned for 5 March \U0001f680 after a three week pilot.' in lines


# -- characters and styles --------------------------------------------------------

def runs_of(s, needle):
    doc = model.Doc(s.get('d'))
    para = next(p for p in doc.paragraphs() if needle in p.text)
    return [(para.text[a:b], style) for a, b, style, _ in para.runs]


def styled(runs, text):
    return next(style for part, style in runs if text in part)


def test_emoji_next_to_and_inside_the_edit():
    s = new_service()
    code, _ = run(s, 'replace', 'd', '--find', '\U0001f680 after a two week',
                  '--with', '\U0001f389 after a one week')
    assert code == 0
    assert ('Public launch is planned for 5 March \U0001f389 after a one week pilot.'
            in lines_of(s))
    code, _ = run(s, 'replace', 'd', '--find', 'under 3 days', '--with', 'under 2 days')
    assert code == 0
    assert any('\U0001f3af Target: refunds in under 2 days.' in x for x in lines_of(s))


def test_family_emoji_is_one_character():
    family = '\U0001f468\u200d\U0001f469\u200d\U0001f467'
    s = new_service()
    run(s, 'replace', 'd', '--find', 'two week', '--with', family + ' week')
    run(s, 'replace', 'd', '--find', family + ' week', '--with', 'two week')
    assert 'Public launch is planned for 5 March \U0001f680 after a two week pilot.' in lines_of(s)


def test_straight_quotes_find_curly_ones_and_keep_them():
    s = new_service()
    code, _ = run(s, 'replace', 'd', '--find', 'fee "as is" or', '--with', 'fee "as sold" or')
    assert code == 0
    assert 'Do we refund the delivery fee \u201cas sold\u201d or in part?' in lines_of(s)


def test_case_only_change():
    s = new_service()
    run(s, 'replace', 'd', '--find', 'Card payments', '--with', 'Card Payments')
    assert 'Card Payments' in lines_of(s)


def test_bold_and_link_survive_on_untouched_words():
    s = new_service()
    code, _ = run(s, 'replace', 'd', '--find',
                  'Shoppers can ask for a refund from the order page. The rules follow the '
                  'refund policy.',
                  '--with',
                  'Buyers can request a refund from the orders page. All rules follow the '
                  'refund policy.')
    assert code == 0
    runs = runs_of(s, 'Buyers')
    assert styled(runs, 'refund').get('bold')
    assert styled(runs, 'refund policy')['link']['url'].endswith('refund-policy')
    assert not styled(runs, 'Buyers').get('bold')
    assert 'link' not in styled(runs, 'All rules')


def test_text_typed_after_a_link_is_not_part_of_the_link():
    s = new_service()
    run(s, 'replace', 'd', '--find', 'refund policy.', '--with', 'refund policy today.')
    assert 'link' not in styled(runs_of(s, 'today'), 'today')


def test_a_changed_bold_word_stays_bold_and_objects_stay():
    s = new_service()
    run(s, 'replace', 'd', '--find', 'for 5 March', '--with', 'for 12 April')
    assert styled(runs_of(s, 'Public launch is'), '12 April').get('bold')
    with pytest.raises(GdocError):
        run(s, 'replace', 'd', '--find', 'Owner: ', '--with', '', '--all', '--nth', '9')
    run(s, 'replace', 'd', '--find', 'Owner: ', '--with', 'Lead: ')
    para = next(p for p in model.Doc(s.get('d')).paragraphs() if p.text.startswith('Lead'))
    assert para.objs and styled(runs_of(s, 'Lead'), 'Lead').get('bold')


def test_old_output_stays_in_one_json_object():
    out = io.StringIO()
    s = new_service()
    code, text = run(s, 'replace', 'd', '--find', 'two week', '--with', 'one week', '--json')
    data = json.loads(text)
    assert code == 0 and data['ok'] and data['verified'] and data['edits'] == 1
    assert out.getvalue() == ''


# -- undo -------------------------------------------------------------------------

@pytest.mark.parametrize('command,argv,added,gone', WRITES,
                         ids=['%d-%s' % (i, w[0]) for i, w in enumerate(WRITES)])
def test_undo_after_each_write(command, argv, added, gone, doc_id):
    s = new_service(doc_id)
    before = dump(s, doc_id)
    run(s, command, doc_id, *argv)
    code, out = run(s, 'undo', doc_id)
    assert code == 0 and out.startswith('OK ') and 'verified' in out, out
    assert dump(s, doc_id) == before


def test_undo_twice_takes_back_two_writes(doc_id):
    s = new_service(doc_id)
    before = dump(s, doc_id)
    run(s, 'replace', doc_id, '--find', 'two week', '--with', 'three week')
    run(s, 'delete', doc_id, '--section', 'Risks', '--expect', 'Payments')
    run(s, 'undo', doc_id)
    code, out = run(s, 'undo', doc_id)
    assert '"three week" -> "two week"' in out          # what undo did, not what it took back
    assert dump(s, doc_id) == before
    with pytest.raises(GdocError) as err:
        run(s, 'undo', doc_id)
    assert err.value.code == 4


def test_undo_keeps_what_somebody_typed_elsewhere(doc_id):
    s = new_service(doc_id)
    run(s, 'set-cell', doc_id, '--table', '0', '--row', 'Pilot', '--col', 'Owner', '--with', 'Lee')
    s.doc(doc_id).batch_update([typed('NEW: ')])
    code, out = run(s, 'undo', doc_id)
    assert code == 0, out
    assert grid_of(s, doc_id, 0)[2][2] == 'Dina'
    assert 'NEW: Refunds for Lumen Shop' in lines_of(s, doc_id)


def grid_of(s, doc_id, n):
    return [r.texts for r in model.Doc(s.doc(doc_id).get()).tables[n].rows]


def test_undo_refuses_when_the_same_place_changed(doc_id):
    s = new_service(doc_id)
    run(s, 'replace', doc_id, '--find', 'two week', '--with', 'three week')
    m = model.find(model.Doc(s.doc(doc_id).get()), 'three week')[0]
    s.doc(doc_id).batch_update([typed('very ', m.flow.index(m.start))])
    before, writes = dump(s, doc_id), s.calls.count('batchUpdate')
    with pytest.raises(GdocError) as err:
        run(s, 'undo', doc_id)
    assert err.value.code == 4
    assert dump(s, doc_id) == before and s.calls.count('batchUpdate') == writes


def test_undo_refuses_to_recreate_an_object(doc_id):
    s = new_service(doc_id)
    run(s, 'delete', doc_id, '--paragraph', 'Owner:', '--expect', 'Owner')
    before = dump(s, doc_id)
    with pytest.raises(GdocError) as err:
        run(s, 'undo', doc_id)
    assert err.value.code == 4 and 'image or a chip' in err.value.message
    assert dump(s, doc_id) == before


def test_undo_dry_run_and_stale_revision(doc_id):
    s = new_service(doc_id)
    before = dump(s, doc_id)
    run(s, 'replace', doc_id, '--find', 'two week', '--with', 'three week')
    writes = s.calls.count('batchUpdate')
    code, out = run(s, 'undo', doc_id, '--dry-run')
    assert code == 0 and out.startswith('DRY RUN') and s.calls.count('batchUpdate') == writes
    s.before_write.append(other(typed('NEW: ')))
    code, out = run(s, 'undo', doc_id)
    assert code == 0, out
    assert 'NEW: Refunds for Lumen Shop' in lines_of(s, doc_id)
    assert service_text(s, doc_id).count('two week') == 1
