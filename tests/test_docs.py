# python-ok: public skill, runs on strangers' machines with no build step; plugin directories reject binaries
"""Every command in the skill's docs runs on the demo document."""
import io
import os
import re
import shlex
import sys

import pytest

from support import new_service  # noqa: F401  (puts the scripts on the path)
from gdoclib import cli, commands, emulator, journal

SKILL = os.path.join(os.path.dirname(__file__), '..', 'skills', 'gdoc-surgical')
FILES = ['SKILL.md', 'references/commands.md', 'references/setup.md', 'references/recipes.md']
FENCE = re.compile(r'(?:<!-- file: (\S+) -->\n)?```(\w*)\n(.*?)\n```', re.S)


def read(name):
    with open(os.path.join(SKILL, name), encoding='utf-8') as f:
        return f.read()


def sections(name):
    """(heading, [(file or None, language, body)]): one section shares one document."""
    for part in re.split(r'(?m)^(?=##+ )', read(name)):
        blocks = FENCE.findall(part)
        if blocks:
            yield part.split('\n', 1)[0], blocks


CASES = [(f, head, blocks) for f in FILES for head, blocks in sections(f)]


@pytest.mark.parametrize('name,head,blocks', CASES,
                         ids=['%s:%s' % (c[0], c[1]) for c in CASES])
def test_documented_commands_run(name, head, blocks, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv('GDOC_SURGICAL_HOME', str(tmp_path / 'home'))
    monkeypatch.setenv('GDOC_SURGICAL_CACHE', str(tmp_path / 'cache'))
    monkeypatch.chdir(tmp_path)

    def fresh():
        for path in (emulator.Service(journal.cache_dir()).path('demo'), journal._path('demo')):
            if os.path.exists(path):
                os.remove(path)

    for filename, language, body in blocks:
        if filename:
            (tmp_path / filename).write_text(body, encoding='utf-8')
        if language != 'bash':
            continue
        fresh_needed = True
        for line in body.splitlines():
            words = shlex.split(line)
            assert words[0] == 'gdoc.py', line
            words = ['demo' if w == 'DOC' else w for w in words[1:]]
            # Sign-in needs a browser and a Google account: check the flags only.
            if words[0] == 'auth':
                commands.build_parser('auth').parse_args(words[1:])
                continue
            # Examples in one block follow each other on one document.
            if fresh_needed:
                fresh()
                fresh_needed = False
            code = cli.main(words)
            out = capsys.readouterr()
            assert code == 0, '%s\n%s%s' % (line, out.out, out.err)


def test_there_are_fifteen_recipes():
    assert len(list(sections('references/recipes.md'))) == 15


INLINE = [c for c in re.findall(r'`([a-z][a-z-]* [^`]*DOC[^`]*)`', read('SKILL.md'))
          if not c.startswith('gdoc.py')]


@pytest.mark.parametrize('command', INLINE)
def test_commands_in_the_skill_table_run(command, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv('GDOC_SURGICAL_HOME', str(tmp_path / 'home'))
    monkeypatch.setenv('GDOC_SURGICAL_CACHE', str(tmp_path / 'cache'))
    monkeypatch.chdir(tmp_path)
    words = ['demo' if w == 'DOC' else w for w in shlex.split(command)]
    if words[0] in ('link', 'style'):  # X and U stand for your own text and address
        words = [{'X': 'reference number', 'U': 'https://example.com'}.get(w, w) for w in words]
    if words[0] == 'undo':
        assert cli.main(['replace', 'demo', '--find', 'two week', '--with', 'three week']) == 0
    if words[0] == 'apply':
        (tmp_path / 'ops.json').write_text(
            '[{"op": "replace", "find": "two week", "with": "three week"}]', encoding='utf-8')
    code = cli.main(words)
    out = capsys.readouterr()
    assert code == 0, out.out + out.err
