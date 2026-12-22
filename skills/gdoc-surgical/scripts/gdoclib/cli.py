# python-ok: public skill, runs on strangers' machines with no build step; plugin directories reject binaries
"""Command line: the read commands. The writing ones live in commands.py."""
import os
import re
import sys

from . import NOT_FOUND, OK, GdocError, Parser, __version__, did_you_mean, md, model

COMMANDS = ('outline', 'find', 'read')
# Words people type first, and the commands that do that.
MEANT = {'edit': 'replace', 'change': 'replace', 'update': 'replace', 'fix': 'replace', 'rewrite': 'replace',
         'show': 'read', 'cat': 'read', 'get': 'read', 'open': 'read', 'search': 'find', 'grep': 'find',
         'toc': 'outline', 'list': 'outline', 'ls': 'outline', 'headings': 'outline', 'add': 'insert', 'write': 'insert',
         'cell': 'set-cell', 'table': 'set-cell', 'row': 'add-row', 'column': 'add-col', 'bold': 'style', 'format': 'style',
         'remove': 'delete', 'rm': 'delete', 'revert': 'undo', 'rollback': 'undo', 'restore': 'undo', 'comment': 'comments',
         'reply': 'comments', 'upload': 'push', 'sync': 'push', 'download': 'pull', 'export': 'pull', 'login': 'auth'}
CAP = 20


def parse_doc(ref):
    """(doc id, tab id or None) from an id, a URL, an alias or `demo`."""
    if '/' not in ref and ref != 'demo':
        from . import tools
        ref = tools.aliases().get(ref, ref)
    m = re.search(r'/document/(?:u/\d+/)?d/([\w-]+)', ref)
    if not m:
        return ref, None
    tab = re.search(r'[?&#]tab=([\w.-]+)', ref)
    return m.group(1), tab.group(1) if tab else None


def backend(args, doc_id):
    from . import api
    if doc_id == 'demo':
        from . import emulator
        from . import journal
        folder = journal.cache_dir()
        service = emulator.Service(folder)
        if not os.path.exists(service.path('demo')):
            service.add(emulator.sample())
        return api.EmulatorApi(service)
    from . import auth
    return api.HttpApi(auth.provider(args))


def outline(doc, tab, limit):
    words = sum(p.words() for p in doc.paragraphs(tab))
    out = ['"%s" rev %s, %d words' % (doc.title, (doc.revision or '????')[:4], words)]
    for t in doc.tabs:
        if tab is not None and t is not tab:
            continue
        if len(doc.tabs) > 1:
            out.append('%sTab "%s" (%s)' % ('  ' * t.depth, t.title, t.id))
        body = t.body
        heads = model.headings(body)
        tops = [(h.top, h) for h in heads]
        tops += [(b.top, b) for b in body.blocks if isinstance(b, model.Table)]
        depth = 0
        for top, b in sorted(tops, key=lambda x: x[0]):
            if isinstance(b, model.Table):
                out.append('  %stable %d: %dx%d [%s]' % (
                    '  ' * depth, b.number, len(b.rows), b.columns,
                    ' | '.join(b.header)[:60]))
                continue
            depth = b.heading
            end = model.section_end(body, b)
            next_head = next((h.top for h in heads if b.top < h.top < end), end)
            count = sum(x.words() for x in body.blocks[b.top + 1:next_head]
                        if isinstance(x, model.Para))
            out.append('  %s%s %s (%dw)' % ('  ' * depth, '#' * max(1, depth),
                                            b.shown()[:60], count))
        images = sum(1 for s in t.segments for p in s.paragraphs()
                     for o in p.objs.values() if o[0] == 'inlineObjectElement')
        extra = ['%d image(s)' % images] if images else []
        extra += sorted(set(s.kind for s in t.segments[1:]))
        if extra:
            out.append('  also: %s' % ', '.join(extra))
    if limit and len(out) > limit:
        out = out[:limit - 1] + ['and %d more lines, --all to see them' % (len(out) - limit + 1)]
    return out


def markdown(doc, args, tab):
    """Markdown of the scope asked for."""
    if args.table is not None:
        t = model.find_table(doc, args.table, tab)
        return 'table %d: %dx%d\n%s' % (t.number, len(t.rows), t.columns, md.render_table(t))
    if args.around:
        matches = model.find(doc, args.around, tab)
        if not matches:
            raise GdocError('Nothing matches "%s".' % args.around, NOT_FOUND)
        para = matches[0].para
        seg = para.seg
        top = model.top_block_of(para)
        return md.join([x for x, _ in md.render_blocks(seg.blocks[max(0, top - 2):top + 3])])
    if args.section:
        head = model.find_section(doc, args.section, tab)
        blocks = head.seg.blocks[head.top:model.section_end(head.seg, head)]
        return md.join([x for x, _ in md.render_blocks(blocks)])
    parts = []
    for seg in doc.segments(tab):
        lines = md.join([x for x, _ in md.render_blocks(seg.blocks)])
        if len(doc.tabs) > 1 or seg.kind != 'body':
            lines = '<!-- %s: %s -->\n%s' % (
                'tab' if seg.kind == 'body' else seg.kind,
                seg.tab.title if seg.kind == 'body' else seg.id, lines)
        parts.append(lines)
    return '\n\n'.join(parts)


def build_parser(command):
    p = Parser(prog='gdoc.py ' + command)
    p.add_argument('words', nargs='*', help='DOC' + (' "text"' if command == 'find' else ''))
    p.add_argument('--id', help='document id, URL or demo')
    p.add_argument('--tab')
    p.add_argument('--account', default='default')
    p.add_argument('--token')
    p.add_argument('--auth', choices=['gcloud'])
    p.add_argument('--json', action='store_true')
    p.add_argument('--all', action='store_true')
    if command == 'find':
        p.add_argument('--regex', action='store_true')
        p.add_argument('--match-case', action='store_true')
        p.add_argument('--section')
        p.add_argument('--limit', type=int, default=CAP)
    if command == 'read':
        p.add_argument('--section')
        p.add_argument('--table')
        p.add_argument('--around')
        p.add_argument('--max', type=int, default=6000)
    return p


def run(command, argv, api=None, out=None):
    out = out or sys.stdout
    args = build_parser(command).parse_intermixed_args(argv)
    words = list(args.words)
    ref = args.id or (words.pop(0) if words else None)
    if not ref:
        raise GdocError('Which document? gdoc.py %s DOC (or demo)' % command, NOT_FOUND)
    doc_id, url_tab = parse_doc(ref)
    api = api or backend(args, doc_id)
    doc = model.Doc(api.get(doc_id))
    tab = doc.tab(args.tab or url_tab)
    emit = lambda value: out.write(value + '\n')

    def emit_json(value):
        import json
        emit(json.dumps(value, ensure_ascii=False, separators=(',', ':')))

    if command == 'outline':
        lines = outline(doc, tab, 0 if args.all or args.json else 60)
        emit_json({'title': doc.title, 'outline': lines}) if args.json else emit('\n'.join(lines))
        return OK
    if command == 'find':
        if not words:
            raise GdocError('Find what? gdoc.py find DOC "text"', NOT_FOUND)
        hits = model.find(doc, words[0], tab, args.section, args.match_case, args.regex)
        shown = hits if args.all else hits[:args.limit]
        if args.json:
            emit_json({'count': len(hits), 'matches': [
                {'n': i + 1, 'place': model.place(doc, m.para), 'context': m.context()}
                for i, m in enumerate(shown)]})
        else:
            for i, m in enumerate(shown):
                emit('%d. [%s] %s' % (i + 1, model.place(doc, m.para), m.context()))
            if len(hits) > len(shown):
                emit('and %d more, --all to see them' % (len(hits) - len(shown)))
        if hits:
            return OK
        if not args.json:
            emit('No match.')
            for p, passage in model.closest(doc, words[0], tab):
                emit('  closest: [%s] %s' % (model.place(doc, p), passage))
        return NOT_FOUND
    text = markdown(doc, args, tab)
    scoped = args.section or args.table is not None or args.around or args.tab or url_tab
    if not (scoped or args.all) and len(text) > args.max:
        emit('\n'.join(outline(doc, tab, 40)))
        emit('%d characters. Read a part: --section NAME, --table N, --tab NAME, '
             '--around "text", or --all.' % len(text))
        return OK
    if not args.all and len(text) > args.max:
        text = '%s\n... %d more characters, use --max %d or --all' % (
            text[:args.max], len(text) - args.max, len(text))
    emit_json({'title': doc.title, 'markdown': text}) if args.json else emit(text)
    return OK


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding='utf-8')
        except (AttributeError, ValueError):
            pass
    if argv[:1] == ['--version']:
        print('gdoc-surgical ' + __version__)
        return OK
    from . import comments, commands, sync, tools
    names = COMMANDS + commands.NAMES + sync.NAMES + comments.NAMES + tools.NAMES
    if argv[:1] in (['-h'], ['--help']):
        print('Usage: gdoc.py COMMAND DOC (DOC = id, URL or demo)\nCommands: %s\n'
              'gdoc.py COMMAND --help lists its flags.' % ', '.join(names))
        return OK
    if not argv or argv[0] not in names:
        print('%sUsage: gdoc.py COMMAND DOC (DOC = id, URL or demo). All commands: gdoc.py --help' % (
            'ERROR no command "%s".%s ' % (argv[0], ' Did you mean %s?' % MEANT[argv[0]] if argv[0] in MEANT
                                           else did_you_mean(argv[0], names)) if argv else ''), file=sys.stderr)
        return NOT_FOUND
    try:
        if argv[0] in commands.NAMES:
            return commands.run(argv[0], argv[1:])
        if argv[0] in sync.NAMES:
            return sync.run(argv[0], argv[1:])
        if argv[0] in comments.NAMES:
            return comments.run(argv[0], argv[1:])
        if argv[0] in tools.NAMES:
            return tools.run(argv[0], argv[1:])
        return run(argv[0], argv[1:])
    except GdocError as exc:
        print('ERROR %s' % exc.message, file=sys.stderr)
        return exc.code
