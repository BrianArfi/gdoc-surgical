# python-ok: public skill, runs on strangers' machines with no build step; plugin directories reject binaries
"""The commands that write, plus list-tables, undo and auth."""
import copy
import sys

from . import CONFLICT, ERROR, NOT_FOUND, OK, GdocError, Parser, journal, model, plan, short, text_value

WRITES = tuple(sorted(plan.OPS)) + tuple(sorted(plan.ALIASES)) + ('apply',)
NAMES = WRITES + ('list-tables', 'undo', 'auth')
CAP = 20

TEXT_FLAGS = ('find', 'with', 'url', 'text', 'table', 'row', 'col', 'cells', 'expect', 'section',
              'md', 'after', 'before', 'paragraph', 'color', 'highlight')
SWITCHES = ('match-case', 'allow-version-regression', 'all', 'start', 'end', 'bold', 'italic',
            'underline', 'strike', 'code', 'clear', 'literal')


def _common(p):
    p.add_argument('--id', help='document id, URL or demo')
    p.add_argument('--tab')
    p.add_argument('--account', default='default')
    p.add_argument('--token')
    p.add_argument('--auth', choices=['gcloud'])
    p.add_argument('--json', action='store_true')


def build_parser(command):
    p = Parser(prog='gdoc.py ' + command)
    if command == 'auth':
        p.add_argument('--client', help='OAuth client JSON from Google Cloud Console')
        p.add_argument('--credentials', help='same as --client')
        p.add_argument('--account', default='default')
        p.add_argument('--token', help='where to write the token file')
        p.add_argument('--wait', type=int, metavar='SECONDS',
                       help='how long to wait for the client file and for the sign-in')
        p.add_argument('--no-browser', action='store_true')
        p.add_argument('--with-comments', action='store_true')
        return p
    p.add_argument('words', nargs='*', help='DOC' + (' ops.json' if command == 'apply' else ''))
    _common(p)
    if command == 'list-tables':
        p.add_argument('--all', action='store_true')
        return p
    p.add_argument('--dry-run', action='store_true', help='print the change, send nothing')
    p.add_argument('--no-verify', action='store_true', help='skip the read-back check')
    if command in ('apply', 'undo'):
        return p
    for name in TEXT_FLAGS:
        p.add_argument('--' + name)
    for name in SWITCHES:
        p.add_argument('--' + name, action='store_true')
    p.add_argument('--rows', action='append', help='add-table: one "a|b" row per flag')
    p.add_argument('--off', action='append', help='style: remove bold, italic, link, ...')
    p.add_argument('--nth', type=int)
    p.add_argument('--heading', type=int)
    p.add_argument('--width', type=float)
    return p


def read_ops(path):
    import json
    try:
        if path == '-':
            text = sys.stdin.buffer.read().decode('utf-8-sig')
        else:
            with open(path, encoding='utf-8-sig') as f:
                text = f.read()
        ops = json.loads(text)
    except (OSError, ValueError) as exc:
        raise GdocError('Cannot read the operations from %s: %s' % (path, exc), NOT_FOUND)
    if isinstance(ops, dict):
        ops = ops.get('ops', [ops])
    if not isinstance(ops, list) or not ops:
        raise GdocError('The operations file is a JSON list like [{"op": "replace", "find": '
                        '"a", "with": "b"}].', NOT_FOUND)
    return ops


# -- the write -----------------------------------------------------------------

def shape(doc):
    """What the read-back check compares: every paragraph and table shape."""
    def walk(blocks, out):
        for b in blocks:
            if isinstance(b, model.Para):
                marks = []
                for a, z, style, _ in b.runs:
                    mark = (bool(style.get('bold')), bool(style.get('italic')), 'link' in style)
                    if marks and marks[-1][1] == mark:
                        marks[-1][0] += z - a
                    else:
                        marks.append([z - a, mark])
                out.append(('p', b.text, b.named, tuple((n, m) for n, m in marks)))
            elif isinstance(b, model.Table):
                out.append(('t', len(b.rows), b.columns))
                for row in b.rows:
                    for cell in row.cells:
                        out.append(('c',))
                        walk(cell.blocks, out)
            else:
                out.append(('o', b.kind))
        return out

    return dict((s.key, walk(s.blocks, [])) for s in doc.segments())


def predict(doc, requests):
    """The document as the emulator says it will be, or None."""
    from . import emulator
    try:
        emu = emulator.from_api(copy.deepcopy(doc.raw))
        emu.batch_update(copy.deepcopy(requests), None)
        return model.Doc(emu.get())
    except Exception:
        return None  # the check is a help, it never blocks a write


def difference(before, predicted, after, exact):
    """None when `after` is what was predicted, else where it is not."""
    want, got = shape(predicted), shape(after)
    if exact:
        for key in sorted(set(want) | set(got)):
            a, b = want.get(key, []), got.get(key, [])
            if a != b:
                i = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
                item = (b[i] if i < len(b) else a[i] if i < len(a) else ('', ''))
                return short(item[1] if item[0] == 'p' else 'a table', 80)
        return None
    # Somebody else also wrote: only the texts this write made must be there.
    def texts(shapes):
        return set(x[1] for items in shapes.values() for x in items if x[0] == 'p')

    missing = sorted((texts(want) - texts(shape(before))) - texts(got))
    return short(missing[0], 80) if missing else None


def send(api, doc_id, make, dry_run=False, verify=True, remember=True):
    """Read, plan with make(doc), write with a revision guard, check.

    Returns a result dict. `make` returns a plan.Batch.
    """
    doc = model.Doc(api.get(doc_id))
    batch = make(doc)
    first = batch.seen
    result = {'title': doc.title, 'lines': batch.lines, 'notes': batch.notes, 'verified': False,
              'rev': doc.revision or '', 'dry_run': dry_run, 'written': False}
    requests = batch.requests()
    if dry_run or not requests:
        return result
    from .api import StaleRevision
    for attempt in range(4):
        if not doc.revision:
            raise GdocError('Google gave no revision for this document. That means no edit '
                            'access: ask the owner to share it with edit rights.', ERROR)
        merge = attempt == 3
        key = 'targetRevisionId' if merge else 'requiredRevisionId'
        predicted = predict(doc, requests)
        try:
            reply = api.batch_update(doc_id, requests, {key: doc.revision})
            break
        except StaleRevision:
            if merge:
                raise GdocError('The document keeps changing, nothing written. Run the same '
                                'command again.', CONFLICT)
            doc = model.Doc(api.get(doc_id))
            try:
                batch = make(doc)
            except GdocError as exc:
                raise GdocError('The document changed while writing, nothing written. %s'
                                % exc.message, exc.code)
            moved = [k for k in first if batch.seen.get(k) != first[k]]
            if moved:
                raise GdocError('The document changed while writing and %s is not what it was. '
                                'Nothing written. Read it again.' % sorted(moved)[0][1],
                                CONFLICT)
            requests = batch.requests()
            result.update(lines=batch.lines, notes=batch.notes, rev=doc.revision or '')
            if not requests:
                return result
    if not isinstance(reply, dict) or not reply.get('documentId'):
        raise GdocError('Google did not confirm the write. Check with gdoc.py read DOC before '
                        'you retry.', ERROR)
    result['written'] = True
    if merge:
        batch.notes.append('The document kept changing: Google merged this write into the '
                           'newest version (targetRevisionId).')
    new_rev = reply.get('writeControl', {}).get('requiredRevisionId') or ''
    result['rev'] = new_rev
    after, alone = predicted, not merge
    if verify:
        try:
            after = model.Doc(api.get(doc_id))
        except GdocError as exc:
            batch.notes.append('Written, but the read-back failed: %s' % exc.message)
            after = None
        if after is not None:
            alone = alone and after.revision == new_rev
            if predicted is None:
                batch.notes.append('Written, not verified.')
            else:
                wrong = difference(doc, predicted, after, alone)
                if wrong is None:
                    result['verified'] = True
                else:
                    result['failed'] = wrong
    if remember:
        ours = after if alone and (verify or predicted is not None) else None
        try:
            journal.record(doc_id, doc, ours, batch.lines)
        except OSError as exc:
            batch.notes.append('Undo is not available for this write: %s' % exc)
    return result


def report(result, doc_id, as_json, out):
    url = ('demo document (local emulator)' if doc_id == 'demo'
           else 'https://docs.google.com/document/d/%s/edit' % doc_id)
    lines, notes = result['lines'], result['notes']
    failed = result.get('failed')
    if as_json:
        import json
        out.write(json.dumps({
            'ok': not failed, 'edits': len(lines), 'title': result['title'],
            'written': result['written'], 'verified': result['verified'],
            'rev': result['rev'], 'lines': lines, 'notes': notes, 'url': url,
            'differs_at': failed}, ensure_ascii=False, separators=(',', ':')) + '\n')
        return ERROR if failed else OK
    rev = (result['rev'] or '????')[:4]
    count = '%d edit%s in "%s"' % (len(lines), '' if len(lines) == 1 else 's', result['title'])
    if result['dry_run']:
        out.write('DRY RUN %s (nothing sent, rev %s)\n' % (count, rev))
    elif not result['written']:
        out.write('OK nothing to change in "%s", it already reads like that\n' % result['title'])
    elif failed:
        out.write('ERROR written, but the read-back differs at "%s". Check with gdoc.py read, '
                  'or take it back with gdoc.py undo.\n' % failed)
    else:
        out.write('OK %s (%s, rev %s)\n'
                  % (count, 'verified' if result['verified'] else 'not verified', rev))
    for line in lines[:CAP]:
        out.write('  %s\n' % line)
    if len(lines) > CAP:
        out.write('  and %d more\n' % (len(lines) - CAP))
    for note in notes:
        out.write('NOTE %s\n' % note)
    out.write(url + '\n')
    return ERROR if failed else OK


def list_tables(doc, tab, args, out):
    tables = [t for t in doc.tables if tab is None or t.seg.tab is tab]
    if args.json:
        import json
        out.write(json.dumps({'tables': [
            {'n': t.number, 'rows': len(t.rows), 'columns': t.columns, 'header': t.header}
            for t in tables]}, ensure_ascii=False, separators=(',', ':')) + '\n')
        return OK
    for t in tables if args.all else tables[:CAP]:
        out.write('TABLE #%d: %dx%d | header: %s\n'
                  % (t.number, len(t.rows), t.columns, ' | '.join(t.header)))
    if len(tables) > CAP and not args.all:
        out.write('and %d more, --all to see them\n' % (len(tables) - CAP))
    if not tables:
        out.write('No tables in this document.\n')
    return OK


def run(command, argv, api=None, out=None):
    from .cli import backend, parse_doc
    out = out or sys.stdout
    args = build_parser(command).parse_intermixed_args(argv)
    if command == 'auth':
        from . import auth
        auth.sign_in(args, out=out)
        return OK
    words = list(args.words)
    ref = args.id or (words.pop(0) if words else None)
    if not ref:
        raise GdocError('Which document? gdoc.py %s DOC (or demo)' % command, NOT_FOUND)
    doc_id, url_tab = parse_doc(ref)
    wanted_tab = args.tab or url_tab
    if command == 'apply':
        if len(words) != 1:
            raise GdocError('gdoc.py apply DOC ops.json (or - for stdin)', NOT_FOUND)
        ops = read_ops(words[0])
    elif words:
        raise GdocError('Unexpected "%s". Put text behind a flag such as --find, and quote it.'
                        % short(words[0], 40), NOT_FOUND)
    elif command in WRITES:
        op = {'op': command}
        for name, value in vars(args).items():
            if name not in ('words', 'id', 'account', 'token', 'auth', 'json', 'dry_run',
                            'no_verify') and value is not None and value is not False:
                op[name] = text_value(value, name == 'md') if name in ('md', 'with', 'text') else value
        ops = [op]
    api = api or backend(args, doc_id)
    if command == 'list-tables':
        doc = model.Doc(api.get(doc_id))
        return list_tables(doc, doc.tab(wanted_tab), args, out)

    if command == 'undo':
        def make(doc):
            return journal.plan_undo(doc, doc_id, predict)
    else:
        def make(doc):
            return plan.build(doc, ops, doc.tab(wanted_tab))

    result = send(api, doc_id, make, args.dry_run, not args.no_verify,
                  remember=command != 'undo')
    if command == 'undo' and result['written'] and not result.get('failed'):
        journal.drop_last(doc_id)
    return report(result, doc_id, args.json, out)
