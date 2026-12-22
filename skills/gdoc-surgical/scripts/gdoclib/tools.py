# python-ok: public skill, runs on strangers' machines with no build step; plugin directories reject binaries
"""doctor, alias and demo."""
import argparse
import glob
import json
import os
import re
import sys

from . import ERROR, NOT_FOUND, OK, GdocError, auth

NAMES = ('doctor', 'alias', 'demo')
PROBE = 'gdoc-surgical-doctor-probe'  # no such document: a 404 proves the API answers


# -- aliases ------------------------------------------------------------------

def alias_path():
    return os.path.join(auth.config_dir(), 'aliases.json')


def aliases():
    try:
        with open(alias_path(), encoding='utf-8') as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def alias(args, out):
    from .cli import parse_doc
    known = aliases()
    words = args.words
    if args.remove:
        if args.remove not in known:
            raise GdocError('No alias "%s". List them: gdoc.py alias' % args.remove, NOT_FOUND)
        del known[args.remove]
        auth.write_private(alias_path(), known)
        out.write('OK removed %s\n' % args.remove)
        return OK
    if not words:
        if args.json:
            out.write(json.dumps({'aliases': known}, separators=(',', ':')) + '\n')
        elif not known:
            out.write('No aliases. Add one: gdoc.py alias NAME DOC\n')
        else:
            for name in sorted(known):
                out.write('%s = %s\n' % (name, known[name]))
        return OK
    if len(words) != 2:
        raise GdocError('gdoc.py alias NAME DOC, or gdoc.py alias to list them', NOT_FOUND)
    name, ref = words
    if not re.match(r'[\w.-]{1,40}$', name) or name == 'demo':
        raise GdocError('An alias is up to 40 letters, digits, . _ or -, and not "demo".',
                        NOT_FOUND)
    ref = known.get(ref, ref)
    if not re.match(r'[\w-]+$', parse_doc(ref)[0]):
        raise GdocError('"%s" is not a document id or URL.' % ref, NOT_FOUND)
    known[name] = ref
    auth.write_private(alias_path(), known)
    out.write('OK %s = %s\n' % (name, ref))
    return OK


# -- doctor -------------------------------------------------------------------

def client_file():
    """The newest OAuth client file nearby. Only its name is looked at."""
    found = []
    for folder in (os.getcwd(), auth.downloads_dir()):
        found += glob.glob(os.path.join(glob.escape(folder), 'client_secret*.json'))
    return max(found, key=os.path.getmtime) if found else None


def _auth_command(args, client=True):
    words = ['gdoc.py auth']
    if args.account != 'default':
        words.append('--account %s' % args.account)
    if args.token:
        words.append('--token "%s"' % args.token)
    found = client_file() if client else None
    if found:
        words.append('--client "%s"' % found)
    return ' '.join(words)


def checks(args, doc_ref):
    """(name, passed, text) per check. Stops at the first failure."""
    from . import api
    from .cli import parse_doc
    version = '.'.join(str(n) for n in sys.version_info[:3])
    if sys.version_info < (3, 9):
        yield 'python', False, '%s is too old. Install Python 3.9 or newer.' % version
        return
    yield 'python', True, version
    doc_id = parse_doc(doc_ref)[0] if doc_ref else None
    if doc_id == 'demo':
        yield 'demo', True, 'runs on the built-in emulator, no sign-in needed'
        return
    name = 'token'
    try:
        provider = auth.provider(args)
        if isinstance(provider, auth.FileToken):
            if not os.path.exists(provider.path):
                yield name, False, 'no sign-in yet (%s). Run: %s' % (provider.path,
                                                                     _auth_command(args))
                return
            scopes = provider.scopes
            provider.token()
            yield name, True, provider.path
            if scopes and not set(scopes) & {auth.DOCS_SCOPE, auth.DRIVE_SCOPE}:
                yield 'permission', False, ('the sign-in does not cover Google Docs. Run: %s'
                                            % _auth_command(args))
                return
            if not scopes:
                yield 'permission', True, 'not recorded in the token file'
            else:
                yield 'permission', True, ('documents and comments'
                                           if auth.DRIVE_SCOPE in scopes else
                                           'documents (comments need: gdoc.py auth '
                                           '--with-comments)')
        else:
            yield name, True, ('from gcloud' if args.auth == 'gcloud'
                               else 'from GDOC_ACCESS_TOKEN')
        name = 'api'
        data = None
        try:
            data = api.HttpApi(provider).get(doc_id or PROBE)
        except api.ApiError as exc:
            if doc_id and 'not enabled' not in exc.message:
                yield 'api', True, 'the Docs API answers'
                name = 'document'
            if doc_id or exc.status != 404:
                raise
        yield 'api', True, 'the Docs API answers'
        if not doc_id:
            yield 'document', True, 'not checked, to check one: gdoc.py doctor DOC'
            return
        name = 'document'
        if not data.get('revisionId'):
            yield name, False, ('read only: ask the owner to share it with edit rights. Then '
                                'run: gdoc.py doctor %s' % doc_ref)
            return
        yield name, True, '"%s", can edit' % data.get('title', '')
    except GdocError as exc:
        text = exc.message
        if 'gdoc.py' not in text and 'gcloud auth' not in text:
            text = '%s Then run: gdoc.py doctor%s' % (text, ' ' + doc_ref if doc_ref else '')
        yield name, False, text


def doctor(args, out):
    if len(args.words) > 1:
        raise GdocError('gdoc.py doctor [DOC]', NOT_FOUND)
    ref = args.id or (args.words[0] if args.words else None)
    results = list(checks(args, ref))
    ok = all(passed for _, passed, _ in results)
    if args.json:
        out.write(json.dumps({'ok': ok, 'checks': [
            {'check': n, 'ok': p, 'text': t} for n, p, t in results]},
            ensure_ascii=False, separators=(',', ':')) + '\n')
    else:
        for name, passed, text in results:
            out.write('%s %s: %s\n' % ('ok  ' if passed else 'FAIL', name, text))
    return OK if ok else ERROR


# -- demo ---------------------------------------------------------------------

TOUR = (
    ('outline', 'demo'),
    ('replace', 'demo', '--find', 'two week pilot', '--with', 'three week pilot'),
    ('set-cell', 'demo', '--table', '1', '--row', 'Payments', '--col', 'Status',
     '--expect', 'Open', '--with', 'Done'),
    ('undo', 'demo'),
)


def demo(args, out):
    """A fresh sample document and a short tour of real commands on it."""
    from . import cli, commands, emulator, journal
    for path in (emulator.Service(journal.cache_dir()).path('demo'), journal._path('demo')):
        if os.path.exists(path):
            os.remove(path)
    out.write('A sample document in the built-in emulator. No Google account, nothing sent.\n')
    for command in TOUR:
        out.write('\n$ gdoc.py %s\n' % ' '.join(
            '"%s"' % w if ' ' in w else w for w in command))
        runner = cli if command[0] in cli.COMMANDS else commands
        runner.run(command[0], list(command[1:]), out=out)
    out.write('\nYour turn: gdoc.py find demo "5 March"   gdoc.py read demo --section Risks\n'
              'Your own document: gdoc.py doctor\n')
    return OK


def run(command, argv, out=None):
    out = out or sys.stdout
    p = argparse.ArgumentParser(prog='gdoc.py ' + command)
    if command == 'alias':
        p.add_argument('words', nargs='*', help='NAME DOC (nothing lists them)')
        p.add_argument('--remove', metavar='NAME')
        p.add_argument('--json', action='store_true')
    elif command == 'doctor':
        p.add_argument('words', nargs='*', help='DOC (optional)')
        p.add_argument('--id')
        p.add_argument('--account', default='default')
        p.add_argument('--token')
        p.add_argument('--auth', choices=['gcloud'])
        p.add_argument('--json', action='store_true')
    args = p.parse_intermixed_args(argv)
    return {'doctor': doctor, 'alias': alias, 'demo': demo}[command](args, out)
