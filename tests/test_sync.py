# python-ok: public skill, runs on strangers' machines with no build step; plugin directories reject binaries
"""pull, diff, push: a local markdown file against an emulated document."""
import io

import pytest

from support import api, dump, emulator, model, new_service, run, service_text

from gdoclib import Change, GdocError, differ, sync


def call(s, command, *argv):
    out = io.StringIO()
    code = sync.run(command, [str(a) for a in argv], api=api.EmulatorApi(s), out=out)
    return code, out.getvalue()


def writes(s):
    return s.calls.count('batchUpdate')


@pytest.fixture
def pulled(tmp_path, doc_id):
    s = new_service(doc_id)
    path = tmp_path / 'doc.md'
    code, _ = call(s, 'pull', doc_id, '-o', path)
    assert code == 0
    return s, path, doc_id


def edit(path, old, new, count=1):
    text = path.read_text(encoding='utf-8')
    assert text.count(old) >= count, old
    path.write_text(text.replace(old, new, count), encoding='utf-8')


def read(path):
    return path.read_text(encoding='utf-8')


# -- pull ----------------------------------------------------------------------

def test_pull_writes_file_and_one_line(tmp_path, doc_id):
    s = new_service(doc_id)
    path = tmp_path / 'doc.md'
    code, out = call(s, 'pull', doc_id, '-o', path)
    assert code == 0 and out.count('\n') == 1 and 'blocks' in out and str(path) in out
    text = read(path)
    assert text.startswith('<!-- gdoc: %s base ' % doc_id)
    assert '<!-- keep: image 1 -->' in text and '| Pilot | 19 February | Dina |' in text
    assert writes(s) == 0


# -- diff ----------------------------------------------------------------------

def test_diff_of_untouched_file_says_nothing(pulled):
    s, path, doc_id = pulled
    code, out = call(s, 'diff', path)
    assert code == 0 and 'No changes' in out and writes(s) == 0


def test_diff_lists_changes_and_writes_nothing(pulled):
    s, path, doc_id = pulled
    edit(path, '# Summary', '# Overview')
    edit(path, '| Pilot | 19 February |', '| Pilot | 26 February |')
    before, text = dump(s, doc_id), read(path)
    code, out = call(s, 'diff', path)
    assert code == 0 and 'Overview' in out and '26 February' in out
    assert writes(s) == 0 and dump(s, doc_id) == before and read(path) == text


def test_diff_shows_a_conflict(pulled):
    s, path, doc_id = pulled
    edit(path, 'two week pilot', 'three week pilot')
    run(s, 'replace', doc_id, '--find', 'two week pilot', '--with', 'one month pilot')
    code, out = call(s, 'diff', path)
    assert code == 4 and 'CONFLICT' in out


# -- push ----------------------------------------------------------------------

def push(s, path, *argv):
    code, out = call(s, 'push', path, *argv)
    assert 'differs' not in out, out
    return code, out


def test_round_trip_sends_nothing(pulled):
    s, path, doc_id = pulled
    before = dump(s, doc_id)
    code, out = push(s, path)
    assert code == 0 and 'nothing to change' in out
    assert writes(s) == 0 and dump(s, doc_id) == before


def test_text_and_heading_edits(pulled):
    s, path, doc_id = pulled
    edit(path, '# Summary', '## Overview')
    edit(path, 'after a two week pilot', 'after a **three week** pilot')
    edit(path, '**5 March**', '**12 March**')
    edit(path, 'Card payments', 'Card and bank payments')
    edit(path, 'Lumen Shop, draft for review', 'Lumen Shop, final')
    code, out = push(s, path)
    assert code == 0 and 'verified' in out and writes(s) == 1
    text = service_text(s, doc_id)
    assert 'Overview' in text and 'Card and bank payments' in text and 'Lumen Shop, final' in text
    assert 'planned for 12 March' in text and 'a three week pilot' in text
    seen = read(path)
    assert '## Overview' in seen and 'after a **three week** pilot' in seen
    assert call(s, 'diff', path)[1] == 'No changes to push.\n'


def test_style_only_edits(pulled):
    s, path, doc_id = pulled
    edit(path, 'from the order page', 'from the **order** page')
    edit(path, 'a **refund**', 'a refund')
    edit(path, '- Wallet balance', '1. Wallet balance')
    assert push(s, path)[0] == 0
    seen = read(path)
    assert 'a refund from the **order** page' in seen and '1. Wallet balance' in seen


def test_list_edits(pulled):
    s, path, doc_id = pulled
    edit(path, '- Wallet balance', '- Wallet balance\n  - Store credit\n- Gift cards')
    edit(path, '- Card payments\n', '')
    assert push(s, path)[0] == 0
    seen = read(path)
    assert '- Wallet balance\n  - Store credit\n- Gift cards\n- Cash' in seen
    assert 'Card payments' not in seen


def test_insert_paragraphs_and_table(pulled):
    s, path, doc_id = pulled
    edit(path, '## Flow', '## Limits\n\nUp to *500* per order.\n\n| Kind | Cap |\n| --- | --- |\n'
         '| Card | 500 |\n\n## Flow')
    edit(path, 'Support gets a short guide before the public launch on 5 March.',
         'Support gets a short guide before the public launch on 5 March.\n\nThe last line.')
    assert push(s, path)[0] == 0
    seen = read(path)
    assert '## Limits\n\nUp to *500* per order.\n\n| Kind | Cap |' in seen
    assert 'March.\n\nThe last line.' in seen


def test_table_cell_new_row_and_deleted_row(pulled):
    s, path, doc_id = pulled
    edit(path, '| Pilot | 19 February | Dina |',
         '| Pilot | 26 February | Dina |\n| **Beta** | 1 March | Lee |')
    edit(path, '| Design review | 12 February | Sam |\n', '')
    edit(path, '| Payments | Dina | Open |', '| Payments | Dina | Closed<br>since May |')
    edit(path, '| Support load | Lee | Watching |',
         '| Support load | Lee | Watching |\n| Abuse | Sam | Open |')
    code, out = push(s, path)
    assert code == 0 and writes(s) == 1, out
    seen = read(path)
    assert ('| --- | --- | --- |\n| Pilot | 26 February | Dina |\n| **Beta** | 1 March | Lee |\n'
            '| Public launch |') in seen
    assert 'Closed<br>since May' in seen and '| Abuse | Sam | Open |\n' in seen


def test_other_column_count_is_refused(pulled):
    s, path, doc_id = pulled
    for row in ('| Version | Date | Change |', '| --- | --- | --- |'):
        text = read(path)
        head, tail = text.split('# Revision history')
        path.write_text(head + '# Revision history' + tail.replace(row, row + ' x |'),
                        encoding='utf-8')
    with pytest.raises(GdocError, match='columns'):
        push(s, path)
    assert writes(s) == 0


def test_edits_on_both_sides_merge(pulled):
    s, path, doc_id = pulled
    edit(path, '# Summary', '# Overview')
    edit(path, '| Pilot | 19 February |', '| Pilot | 26 February |')
    run(s, 'replace', doc_id, '--find', 'two week pilot', '--with', 'one month pilot')
    run(s, 'replace', doc_id, '--find', 'Design review', '--with', 'Design sign-off')
    run(s, 'style', doc_id, '--find', 'Card payments', '--underline')
    code, out = push(s, path)
    assert code == 0, out
    seen = read(path)
    for wanted in ('# Overview', 'one month pilot', '| Design sign-off |', '| 26 February |'):
        assert wanted in seen


def test_same_block_conflicts_and_nothing_is_overwritten(pulled):
    s, path, doc_id = pulled
    edit(path, 'two week pilot', 'three week pilot')
    edit(path, '# Summary', '# Overview')
    edit(path, '| Pilot | 19 February |', '| Pilot | 26 February |')
    run(s, 'replace', doc_id, '--find', 'two week pilot', '--with', 'one month pilot')
    run(s, 'replace', doc_id, '--find', '19 February', '--with', '20 February')
    code, out = push(s, path)
    assert code == 4 and 'CONFLICT' in out
    text = service_text(s, doc_id)
    assert 'one month pilot' in text and '20 February' in text and 'Overview' in text
    assert 'three week' not in text and '26 February' not in text
    seen = read(path)
    assert seen.count('<!-- conflict: live now says') == 2
    assert seen.index('one month pilot') < seen.index('three week pilot')
    assert '| Pilot | 26 February |' in seen
    with pytest.raises(GdocError, match='conflict comment'):
        push(s, path)
    lines, skip = [], False
    for line in seen.split('\n'):
        skip = skip or line.startswith('<!-- conflict:')
        if not skip:
            lines.append(line)
        elif line.endswith('-->'):
            skip = False
    path.write_text('\n'.join(lines), encoding='utf-8')
    code, out = push(s, path)
    assert code == 0, out
    text = service_text(s, doc_id)
    assert 'three week pilot' in text and '26 February' in text and 'one month' not in text


def test_ours_wins(pulled):
    s, path, doc_id = pulled
    edit(path, 'two week pilot', 'three week pilot')
    run(s, 'replace', doc_id, '--find', 'two week pilot', '--with', 'one month pilot')
    assert push(s, path, '--ours')[0] == 0
    assert 'three week pilot' in service_text(s, doc_id)


def test_delete_against_change_is_a_conflict(pulled):
    s, path, doc_id = pulled
    edit(path, '- Wallet balance\n', '')
    edit(path, 'The shopper picks items', 'The buyer picks items')
    run(s, 'replace', doc_id, '--find', 'Wallet balance', '--with', 'Wallet credit')
    run(s, 'delete', doc_id, '--paragraph', 'The shopper picks items', '--expect', 'shopper')
    code, out = push(s, path)
    assert code == 4, out
    assert 'Wallet credit' in service_text(s, doc_id)
    assert 'buyer' not in service_text(s, doc_id)
    assert 'deleted live' in read(path) and 'The buyer picks items' in read(path)


def test_removed_placeholder_is_refused(pulled):
    s, path, doc_id = pulled
    edit(path, '<!-- keep: image 1 -->\n', '')
    with pytest.raises(GdocError, match='placeholder'):
        push(s, path)
    assert writes(s) == 0


def test_removed_inline_placeholder_is_refused(pulled):
    s, path, doc_id = pulled
    edit(path, '{{person: Dana Reed}}', 'Dana')
    with pytest.raises(GdocError, match='placeholders'):
        push(s, path)
    assert writes(s) == 0


def test_edit_around_placeholder_keeps_it(pulled):
    s, path, doc_id = pulled
    edit(path, 'under 3 days', 'under 2 days')
    edit(path, '**Owner:** ', '**Lead:** ')
    assert push(s, path)[0] == 0
    assert '**Lead:** {{person: Dana Reed}} 🎯 Target: refunds in under 2 days.' in read(path)


def test_delete_guard(pulled):
    s, path, doc_id = pulled
    text = read(path)
    start, end = text.index('# Timeline'), text.index('## Flow')
    path.write_text(text[:start] + text[end:], encoding='utf-8')
    with pytest.raises(GdocError, match='allow-delete'):
        push(s, path)
    assert writes(s) == 0
    code, out = push(s, path, '--dry-run')
    assert code == 0 and 'allow-delete' in out and writes(s) == 0
    code, out = push(s, path, '--allow-delete')
    assert code == 0, out
    assert 'Design review' not in service_text(s, doc_id)


def test_a_change_late_in_a_long_line_shows_the_words_that_differ():
    long = 'Public launch is planned for the week after the pilot, and support is ready from **5 March** in both offices'
    was, new = differ(long, long.replace('5 March', '6 March'))
    assert '5 March' in was and '6 March' in new and was != new and max(len(was), len(new)) < 60
    assert was.startswith('...') and differ('Open', 'Done') == ('Open', 'Done')
    assert differ(long, long + ' and one more')[1].endswith('and one more')
    head = differ('A' * 200 + ' one', 'B' * 200 + ' one')
    assert head[0] != head[1] and len(head[0]) <= 120
    line = Change('change ', 'Open', 'Done')
    assert line == 'change "Open" -> "Done"' and line.back == 'change "Done" -> "Open"'


def test_undo_of_a_push(pulled):
    s, path, doc_id = pulled
    before = dump(s, doc_id)
    edit(path, '# Summary', '# Overview')
    edit(path, '- Wallet balance', '- Wallet balance\n- Gift cards')
    edit(path, '| Pilot | 19 February | Dina |',
         '| Pilot | 26 February | Dina |\n| Beta | 1 March | Lee |')
    edit(path, 'Internal', 'Internal only')
    assert push(s, path)[0] == 0
    assert dump(s, doc_id) != before
    code, out = run(s, 'undo', doc_id)
    assert code == 0, out
    assert dump(s, doc_id) == before


def test_write_between_read_and_push_is_merged(pulled):
    s, path, doc_id = pulled
    edit(path, '# Summary', '# Overview')

    def other(doc):
        doc.batch_update([{'insertText': {'location': {'index': 1, 'tabId': 't.rollout'},
                                          'text': 'Draft. '}}], None)

    s.before_write.append(other)
    assert push(s, path)[0] == 0
    text = service_text(s, doc_id)
    assert 'Overview' in text and 'Draft. Rollout plan' in text
