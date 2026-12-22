# python-ok: public skill, runs on strangers' machines with no build step; plugin directories reject binaries
"""What an agent reads and writes for three jobs on the built-in demo document.

    python tests/bench_tokens.py

Offline. Tokens are an estimate: characters / 4, not a model's tokenizer.
"read" is what the commands print. "write" is the command lines the agent types.
The other way is: read the whole document as Markdown, write the whole document
back with the change. The size of SKILL.md is not counted on either side.
"""
import os
import subprocess
import sys
import tempfile

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
GDOC = os.path.join(ROOT, 'skills', 'gdoc-surgical', 'scripts', 'gdoc.py')

NEW_SECTION = '## Open points\\n- Agree the refund limit\\n- Name an owner for support'

# name, commands of this tool, (old, new) text of the whole-document way
JOBS = [
    ('Fix one line',
     [['find', 'demo', 'two week pilot'],
      ['replace', 'demo', '--find', 'two week pilot', '--with', 'three week pilot']],
     ('two week pilot', 'three week pilot')),
    ('Update one table cell',
     [['read', 'demo', '--table', '1'],
      ['set-cell', 'demo', '--table', '1', '--row', 'Payments', '--col', 'Status',
       '--with', 'Done', '--expect', 'Open']],
     ('| Payments | Dina | Open |', '| Payments | Dina | Done |')),
    ('Add a section',
     [['outline', 'demo'],
      ['insert', 'demo', '--section', 'Risks', '--md', NEW_SECTION]],
     ('# Revision history', NEW_SECTION.replace('\\n', '\n') + '\n\n# Revision history')),
]


def run(cache, *argv):
    env = dict(os.environ, GDOC_SURGICAL_CACHE=cache, PYTHONUTF8='1')
    done = subprocess.run([sys.executable, GDOC] + list(argv), env=env, timeout=30,
                          capture_output=True, encoding='utf-8')
    if done.returncode:
        raise SystemExit('gdoc.py %s: exit %d\n%s' % (argv[0], done.returncode, done.stderr))
    return done.stdout


def typed(argv):
    """The command line as the agent writes it."""
    return 'gdoc.py ' + ' '.join('"%s"' % w if ' ' in w else w for w in argv)


def measure():
    """[(job, read, write, whole read, whole write)] in characters."""
    rows = []
    for name, commands, (old, new) in JOBS:
        with tempfile.TemporaryDirectory() as cache:
            whole = run(cache, 'read', 'demo', '--all')
            if old not in whole:
                raise SystemExit('%s: "%s" is not in the demo document' % (name, old))
            read = sum(len(run(cache, *c)) for c in commands)
            write = sum(len(typed(c)) for c in commands)
        rows.append((name, read, write, len(whole), len(whole.replace(old, new, 1))))
    return rows


def main():
    def tokens(chars):
        return (chars + 3) // 4

    print('Demo document, estimated tokens (characters / 4). read + write = total.\n')
    print('| Job | This tool | Whole document |')
    print('| :-- | --: | --: |')
    for name, read, write, whole_read, whole_write in measure():
        print('| %s | %d + %d = %d | %d + %d = %d |' % (
            name, tokens(read), tokens(write), tokens(read) + tokens(write),
            tokens(whole_read), tokens(whole_write),
            tokens(whole_read) + tokens(whole_write)))


if __name__ == '__main__':
    main()
