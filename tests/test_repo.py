# python-ok: public skill, runs on strangers' machines with no build step; plugin directories reject binaries
"""The repository rules: versions in step, sizes, paths, private text."""
import json
import os
import re
import subprocess
import sys

from support import new_service  # noqa: F401  (puts the scripts on the path)
from gdoclib import __version__

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
SKILL = os.path.join(ROOT, 'skills', 'gdoc-surgical')


def read(*parts):
    with open(os.path.join(*parts), encoding='utf-8') as f:
        return f.read()


def files():
    names = subprocess.check_output(
        ['git', 'ls-files', '--cached', '--others', '--exclude-standard'],
        cwd=ROOT, timeout=30).decode('utf-8').splitlines()
    return [n for n in names if os.path.exists(os.path.join(ROOT, n))]


TEXT = [n for n in files() if not n.endswith(('.png', '.gif'))]


def test_one_version_everywhere():
    version = read(ROOT, 'VERSION').strip()
    plugin = json.loads(read(ROOT, '.claude-plugin', 'plugin.json'))
    assert version == __version__ == plugin['version']
    top = re.search(r'(?m)^## \[(\d[^\]]*)\]', read(ROOT, 'CHANGELOG.md'))
    assert top.group(1) == version


def test_marketplace_matches_the_plugin():
    plugin = json.loads(read(ROOT, '.claude-plugin', 'plugin.json'))
    market = json.loads(read(ROOT, '.claude-plugin', 'marketplace.json'))
    entry, = market['plugins']
    assert entry['name'] == market['name'] == plugin['name']
    assert entry['source'] == './'
    assert entry['description'] == plugin['description']


def test_frontmatter_and_size():
    text = read(SKILL, 'SKILL.md')
    assert len(text.encode('utf-8')) <= 4800
    head = text.split('---\n')[1]
    fields = dict(line.split(': ', 1) for line in head.strip().splitlines())
    assert fields['name'] == os.path.basename(SKILL)
    assert len(fields['description']) < 480
    assert 'Use when' in fields['description'] and 'Not for' in fields['description']


def test_paths_named_in_skill_md_exist():
    text = read(SKILL, 'SKILL.md')
    named = re.findall(r'SKILL_DIR/([\w./-]+)', text) + re.findall(r'\]\(([\w./-]+)\)', text)
    assert named
    for path in named:
        assert os.path.exists(os.path.join(SKILL, path)), path
    assert os.path.exists(os.path.join(SKILL, 'LICENSE'))
    for name in os.listdir(os.path.join(SKILL, 'references')):
        assert os.path.getsize(os.path.join(SKILL, 'references', name)) < 12 * 1024, name


def test_directory_rules():
    for name in files():
        path = os.path.join(ROOT, name)
        assert not os.path.islink(path), name
        if not name.endswith(('.png', '.gif')):
            assert os.path.getsize(path) < 256 * 1024, name
    assert 'export-ignore' not in read(ROOT, '.gitattributes')
    assert not os.path.exists(os.path.join(ROOT, '.gitmodules'))


def test_no_long_dashes():
    for name in TEXT:
        if name.endswith(('.md', '.py')):
            text = read(ROOT, name)
            assert '\u2014' not in text and '\u2013' not in text, name


def test_no_private_paths_or_secrets():
    # Written in pieces so that this file does not match itself.
    bad = re.compile('|'.join([
        '/ho' + 'me/', r'[A-Za-z]:\\+Us' + r'ers\b', '@gm' + 'ail',
        r'ya29\.[\w-]{20,}', r'GOCSPX-[\w-]{10,}', r'AIza[\w-]{30,}',
        r'1//[\w-]{30,}', r'-----BEGIN [A-Z ]*PRIVATE KEY']))
    for name in TEXT:
        found = bad.search(read(ROOT, name))
        assert not found, '%s: %s' % (name, found and found.group(0)[:12])


def test_the_token_benchmark_runs():
    done = subprocess.run([sys.executable, os.path.join(ROOT, 'tests', 'bench_tokens.py')],
                          capture_output=True, encoding='utf-8', timeout=120)
    assert done.returncode == 0, done.stderr
    assert '| Add a section |' in done.stdout


def test_eight_evals():
    with open(os.path.join(ROOT, 'evals', 'evals.json'), encoding='utf-8') as f:
        data = json.load(f)
    assert data['skill_name'] == 'gdoc-surgical' and len(data['evals']) == 8


def test_install_block_is_marked():
    text = read(ROOT, 'README.md')
    block = text.split('<!-- install:start -->')[1].split('<!-- install:end -->')[0]
    for line in ('claude plugin install gdoc-surgical', 'npx skills add BrianArfi/gdoc-surgical',
                 'gdoc-surgical.zip'):
        assert line in block


def test_links_and_pictures_in_the_docs_exist():
    pages = [n for n in files() if n.endswith('.md') and (n == 'README.md' or n.startswith('docs/'))
             and os.path.basename(n) != 'readme-snippets.md']
    for name in pages:
        for link in re.findall(r'\]\(([^)\s]+)\)', read(ROOT, name)):
            path = link.split('#')[0]
            if path and '://' not in path:
                assert os.path.exists(os.path.join(ROOT, os.path.dirname(name), path)), (name, link)


def test_help_works_from_another_folder(tmp_path):
    entry = os.path.join(SKILL, 'scripts', 'gdoc.py')
    done = subprocess.run([sys.executable, entry, '--help'], cwd=str(tmp_path),
                          capture_output=True, encoding='utf-8', timeout=30)
    assert done.returncode == 0 and 'Usage' in done.stdout, done.stderr
