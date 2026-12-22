#!/usr/bin/env python3
# python-ok: public skill, runs on strangers' machines with no build step; plugin directories reject binaries
"""gdoc_surgical.py, the 1.0 entry point. It forwards to skills/gdoc-surgical/scripts/gdoc.py."""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, 'skills', 'gdoc-surgical', 'scripts'))

from gdoclib import __version__, cli, commands, comments, sync, tools  # noqa: E402


def changelog(mode):
    with open(os.path.join(HERE, 'CHANGELOG.md'), encoding='utf-8') as f:
        text = f.read().rstrip('\n')
    if mode != 'full':
        heads = [line[3:].strip() for line in text.splitlines() if line.startswith('## [')]
        text = '\n'.join(['gdoc-surgical %s' % __version__] + heads +
                         ['', 'Full text: --changelog full'])
    return text


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if '--changelog' in argv:
        cli_mode = argv[argv.index('--changelog') + 1:][:1]
        sys.stdout.reconfigure(encoding='utf-8')
        print(changelog(cli_mode[0] if cli_mode else 'list'))
        return 0
    # 1.0 allowed flags before the command.
    names = cli.COMMANDS + commands.NAMES + sync.NAMES + comments.NAMES + tools.NAMES
    for i, word in enumerate(argv):
        if word in names and (i == 0 or not argv[i - 1].startswith('--')):
            argv.insert(0, argv.pop(i))
            break
    return cli.main(argv)


if __name__ == '__main__':
    sys.exit(main())
