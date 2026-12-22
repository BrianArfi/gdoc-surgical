# python-ok: public skill, runs on strangers' machines with no build step; plugin directories reject binaries
"""What an agent reads and writes for three jobs, on the built-in demo document and on a long one.

    python tests/bench_tokens.py              # the demo document, then one of 40 pages
    python tests/bench_tokens.py --pages 0    # the demo document only

Offline. Tokens are an estimate: characters / 4, not a model's tokenizer.
"read" is what the commands print. "write" is the command lines the agent types.
The other way is: read the whole document as Markdown, write the whole document
back with the change. The size of SKILL.md is not counted on either side.
"""
import argparse
import os
import random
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


def pages_of_text(pages):
    """Made-up sections, about 450 words to a page, the same ones on every run."""
    rnd = random.Random(1)
    who = ['The team', 'A customer', 'Support', 'Finance', 'The driver', 'A partner', 'The site lead', 'Marketing']
    does = ['checks', 'sends', 'updates', 'reviews', 'moves', 'closes', 'reports', 'confirms']
    what = ['the order list', 'a late invoice', 'the stock count', 'the delivery plan', 'a refund request', 'the price table', 'the weekly note']
    when = ['every Monday', 'before noon', 'at the end of the month', 'when a payment fails', 'after the pilot', 'with the next release', 'on request']
    out = []
    for n in range(pages):
        out.append('## Area %d: %s' % (n + 1, rnd.choice(what)[2:].strip().capitalize()))
        for _ in range(3):
            words, text = 0, []
            while words < 150:
                line = '%s %s %s %s.' % (rnd.choice(who), rnd.choice(does), rnd.choice(what), rnd.choice(when))
                words += len(line.split())
                text.append(line)
            out.append(' '.join(text))
    return '\n\n'.join(out)


def measure(pages=0):
    """[(job, read, write, whole read, whole write)] in characters."""
    rows = []
    for name, commands, (old, new) in JOBS:
        with tempfile.TemporaryDirectory() as cache:
            if pages:
                path = os.path.join(cache, 'long.md')
                run(cache, 'pull', 'demo', '-o', path)
                with open(path, encoding='utf-8') as f:
                    text = f.read()
                with open(path, 'w', encoding='utf-8', newline='\n') as f:
                    f.write(text.replace('# Revision history', pages_of_text(pages) + '\n\n# Revision history', 1))
                run(cache, 'push', path)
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

    ap = argparse.ArgumentParser(description='Token benchmark, offline.')
    ap.add_argument('--pages', type=int, default=40, help='length of the long document (0: skip it)')
    for pages in [0] + [n for n in [ap.parse_args().pages] if n]:
        print('%s, estimated tokens (characters / 4). read + write = total.\n' % (
            'Document of about %d pages' % pages if pages else 'Demo document'))
        print('| Job | This tool | Whole document | Times fewer |')
        print('| :-- | --: | --: | --: |')
        for name, read, write, whole_read, whole_write in measure(pages):
            mine, whole = tokens(read) + tokens(write), tokens(whole_read) + tokens(whole_write)
            print('| %s | %d + %d = %d | %s + %s = %s | %d |' % (
                name, tokens(read), tokens(write), mine, format(tokens(whole_read), ','),
                format(tokens(whole_write), ','), format(whole, ','), round(whole / mine)))
        print()


if __name__ == '__main__':
    main()
