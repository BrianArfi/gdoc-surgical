# python-ok: public skill, runs on strangers' machines with no build step; plugin directories reject binaries
"""Shared helpers of the tests: an emulated document and ways to look at it."""
import io
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..',
                                'skills', 'gdoc-surgical', 'scripts'))
sys.path.insert(1, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
# The tests never write into the real cache folder.
os.environ.setdefault('GDOC_SURGICAL_CACHE', tempfile.mkdtemp(prefix='gdoc-test-'))

from gdoclib import api, commands, emulator, model  # noqa: E402


def new_service(doc_id='d'):
    s = emulator.Service()
    s.add(emulator.sample(doc_id))
    return s


def run(s, command, *argv):
    out = io.StringIO()
    code = commands.run(command, list(argv), api=api.EmulatorApi(s), out=out)
    return code, out.getvalue()


def _look(blocks, out):
    for b in blocks:
        if isinstance(b, model.Para):
            marks = []
            for a, z, style, _ in b.runs:
                key = repr(sorted((k, v) for k, v in style.items()))
                if marks and marks[-1][1] == key:
                    marks[-1][0] += b.text[a:z]
                else:
                    marks.append([b.text[a:z], key])
            pstyle = sorted((k, v) for k, v in b.pstyle.items() if k != 'headingId')
            bullet = (b.list_kind, b.level) if b.bullet is not None else None
            out.append(('p', repr(pstyle), bullet, tuple(tuple(m) for m in marks)))
        elif isinstance(b, model.Table):
            out.append(('table', len(b.rows), b.columns))
            for row in b.rows:
                for cell in row.cells:
                    out.append(('cell',))
                    _look(cell.blocks, out)
        else:
            out.append(('other', b.kind))
    return out


def dump(s, doc_id='d'):
    """Everything a reader sees: text, styles, paragraph styles, bullets, tables."""
    doc = model.Doc(s.doc(doc_id).get())
    return dict((seg.key, _look(seg.blocks, [])) for seg in doc.segments())


def lines_of(s, doc_id='d'):
    doc = model.Doc(s.doc(doc_id).get())
    return [p.body_text for p in doc.paragraphs()]


def service_text(s, doc_id='d'):
    return '\n'.join(lines_of(s, doc_id))
