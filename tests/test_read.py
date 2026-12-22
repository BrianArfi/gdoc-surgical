# python-ok: public skill, runs on strangers' machines with no build step; plugin directories reject binaries
"""Step 1: model, emulator and the read commands."""
import io
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..',
                                'skills', 'gdoc-surgical', 'scripts'))
from gdoclib import api, cli, emulator, md, model  # noqa: E402


def service():
    s = emulator.Service()
    s.add(emulator.sample('d'))
    return s


def run(command, *args):
    out = io.StringIO()
    code = cli.run(command, list(args), api=api.EmulatorApi(service()), out=out)
    return code, out.getvalue()


def test_all_tabs_and_segments_are_read():
    doc = model.Doc(service().get('d'))
    assert [t.title for t in doc.tabs] == ['Spec', 'Rollout', 'Notes']
    assert {s.kind for s in doc.segments()} == {'body', 'header', 'footer', 'footnote'}
    assert len(model.find(doc, '5 March')) == 3


def test_indexes_count_utf16_and_objects():
    s = service()
    doc = model.Doc(s.get('d'))
    items = s.docs['d'].data['tabs'][0]['segments']['']['items']
    for needle in ('Target', 'after a two week'):
        m = model.find(doc, needle)[0]
        at = m.flow.index(m.start)
        assert items[at][0] == 'c' and items[at][1] == needle[0]


def test_render_and_parse_keep_the_text():
    doc = model.Doc(service().get('d'))
    for p in doc.paragraphs():
        line = md.render_para(p)
        if line is None or line.startswith('<!--'):
            continue
        assert md.parse_line(line)['text'] == p.body_text, line


def test_round_trip_of_the_emulator():
    s = service()
    raw = s.get('d')
    assert emulator.from_api(raw).get()['tabs'] == raw['tabs']


def test_commands():
    code, out = run('outline', 'd')
    assert code == 0 and 'Timeline' in out and 'table 0: 4x3' in out
    code, out = run('find', 'd', '5 march')
    assert code == 0 and out.count('\n') == 3
    code, out = run('find', 'd', 'Public lanch is planed')
    assert code == 2 and 'closest:' in out
    code, out = run('read', 'd', '--section', 'Risks')
    assert code == 0 and '| Payments | Dina | Open |' in out
