# python-ok: public skill, runs on strangers' machines with no build step; plugin directories reject binaries
"""pull, diff, push: a local markdown file against an emulated document."""
import io

import pytest

from support import api, dump, emulator, model, new_service, run, service_text

from gdoclib import GdocError, sync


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
