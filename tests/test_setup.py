# python-ok: public skill, runs on strangers' machines with no build step; plugin directories reject binaries
"""auth, doctor, alias and demo. Made-up files and a tiny server on 127.0.0.1."""
import io
import json
import os
import re
import sys
import threading
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from support import api, new_service  # noqa: F401  (sets the path and the cache folder)

from gdoclib import ERROR, NOT_FOUND, OK, GdocError, auth, cli, commands, comments, sync, tools

TOKEN = 'made-up-access'
DISABLED = 'Google Docs API has not been used in project 1 before or it is disabled.'


class Google(object):
    """The token endpoint and documents.get, as much as these tests need."""

    def __init__(self):
        self.forms = []
        self.gets = []
        self.answers = {'open': (200, {'title': 'Made up', 'revisionId': 'r1'}),
                        'view': (200, {'title': 'Read only'})}
        self.default = (404, 'Requested entity was not found.')
        self.token_status = 200
        self.token_error = {'error': 'invalid_grant'}
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def reply(self, status, body):
                data = json.dumps(body).encode('utf-8')
                self.send_response(status)
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self):
                raw = self.rfile.read(int(self.headers['Content-Length'])).decode('ascii')
                outer.forms.append(dict(urllib.parse.parse_qsl(raw)))
                if outer.token_status != 200:
                    self.reply(outer.token_status, outer.token_error)
                    return
                self.reply(200, {'access_token': TOKEN, 'refresh_token': 'made-up-refresh',
                                 'expires_in': 3600})

            def do_GET(self):
                doc_id = urllib.parse.urlparse(self.path).path.rsplit('/', 1)[-1]
                outer.gets.append((doc_id, self.headers['Authorization']))
                status, body = outer.answers.get(doc_id, outer.default)
                self.reply(status, body if status == 200 else {'error': {'message': body}})

            def log_message(self, *_):
                pass

        self.server = HTTPServer(('127.0.0.1', 0), Handler)
        self.url = 'http://127.0.0.1:%d' % self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def google(monkeypatch):
    server = Google()
    monkeypatch.setattr(api, 'DOCS', server.url + '/v1/documents')
    yield server
    server.close()


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    """No test sees a real token, client file or Downloads folder."""
    downloads = tmp_path / 'Downloads'
    downloads.mkdir()
    for name in ('GDOC_ACCESS_TOKEN', 'GDOC_SURGICAL_TOKEN', 'GDOC_PROJECT'):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv('GDOC_SURGICAL_HOME', str(tmp_path / 'config'))
    monkeypatch.setattr(auth, 'downloads_dir', lambda: str(downloads))
    monkeypatch.chdir(tmp_path)
    return tmp_path


def client_json(folder, google, name='client_secret_made_up.json'):
    path = folder / name
    path.write_text(json.dumps({'installed': {
        'client_id': 'made-up-id', 'client_secret': 'made-up-secret',
        'token_uri': google.url + '/token'}}), encoding='utf-8')
    return str(path)


def token_file(home, google, **extra):
    data = {'token': TOKEN, 'refresh_token': 'made-up-refresh', 'client_id': 'made-up-id',
            'client_secret': 'made-up-secret', 'token_uri': google.url + '/token',
            'scopes': [auth.DOCS_SCOPE], 'expiry': '2999-01-01T00:00:00Z'}
    data.update(extra)
    path = home / 'config' / 'default.json'
    auth.write_private(str(path), data)
    return path


def call(*argv):
    out = io.StringIO()
    if argv[0] == 'auth':
        code = commands.run('auth', list(argv[1:]), out=out)
    else:
        code = tools.run(argv[0], list(argv[1:]), out=out)
    return code, out.getvalue()


# -- auth ---------------------------------------------------------------------

def paste(monkeypatch, out, state=None):
    """Play the person who copies the redirect address into the terminal."""
    class Typed(object):
        def readline(self):
            link = re.search(r'^https://accounts\S+$', out.getvalue(), re.M).group(0)
            query = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(link).query))
            assert query['code_challenge_method'] == 'S256'
            return '%s/?code=made-up-code&state=%s\n' % (query['redirect_uri'],
                                                        state or query['state'])

    monkeypatch.setattr('sys.stdin', Typed())


def test_sign_in_without_a_browser(home, google, monkeypatch):
    out = io.StringIO()
    paste(monkeypatch, out)
    commands.run('auth', ['--client', client_json(home, google), '--no-browser'], out=out)
    saved = json.loads((home / 'config' / 'default.json').read_text(encoding='utf-8'))
    assert saved['token'] == TOKEN and saved['scopes'] == [auth.DOCS_SCOPE]
    assert google.forms[0]['code'] == 'made-up-code' and google.forms[0]['code_verifier']
    assert 'gdoc.py doctor' in out.getvalue()


def test_signing_in_again_needs_no_client_file(home, google, monkeypatch):
    token_file(home, google)
    out = io.StringIO()
    paste(monkeypatch, out)
    commands.run('auth', ['--no-browser', '--with-comments'], out=out)
    saved = json.loads((home / 'config' / 'default.json').read_text(encoding='utf-8'))
    assert auth.DRIVE_SCOPE in saved['scopes'] and 'Five steps' not in out.getvalue()


def test_a_wrong_state_saves_nothing(home, google, monkeypatch):
    out = io.StringIO()
    paste(monkeypatch, out, state='someone-else')
    with pytest.raises(GdocError) as caught:
        commands.run('auth', ['--client', client_json(home, google), '--no-browser'], out=out)
    assert 'state' in caught.value.message
    assert not (home / 'config').exists() and not google.forms


def test_sign_in_waits_for_the_downloaded_file_and_uses_the_browser(home, google, monkeypatch):
    def browse(link):
        query = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(link).query))
        address = '%s/?code=made-up-code&state=%s' % (query['redirect_uri'], query['state'])
        threading.Thread(target=lambda: urllib.request.urlopen(address, timeout=10).read(),
                         daemon=True).start()

    monkeypatch.setattr(webbrowser, 'open', browse)
    client_json(home / 'Downloads', google)
    code, out = call('auth', '--wait', '20')
    assert code == OK and 'Using the client file' in out and 'OK token saved' in out


def test_without_a_terminal_sign_in_never_waits_for_a_file(home, google, monkeypatch):
    (home / 'Downloads').mkdir(exist_ok=True)
    old = client_json(home / 'Downloads', google)
    os.utime(old, (1, 1))                                   # last year's download is not this one
    monkeypatch.setattr(sys, 'stdin', io.StringIO(''))
    monkeypatch.setattr(auth, 'wait_for_client', lambda folder, seconds, since=None, real=auth.wait_for_client:
                        real(folder, seconds, since) if seconds == 0 else pytest.fail('it waited'))
    out = io.StringIO()
    with pytest.raises(GdocError) as caught:
        commands.run('auth', [], out=out)
    assert 'Five steps' in out.getvalue() and 'again when the file is in' in caught.value.message


def test_a_missing_client_path_says_what_to_run():
    with pytest.raises(GdocError) as caught:
        call('auth', '--client', 'nope.json')
    assert 'gdoc.py auth' in caught.value.message


def test_an_expired_token_is_refreshed_and_saved(home, google):
    path = token_file(home, google, token='old', expiry='2000-01-01T00:00:00Z')
    assert auth.FileToken(str(path)).token() == TOKEN
    assert google.forms[0]['grant_type'] == 'refresh_token'
    assert json.loads(path.read_text(encoding='utf-8'))['token'] == TOKEN


def test_a_typo_gets_the_nearest_word_not_a_wall(capsys):
    assert cli.main(['replace', 'demo', '--fnd', 'x']) == NOT_FOUND
    flag = capsys.readouterr().err
    assert 'Did you mean --find?' in flag and flag.count('\n') == 1 and len(flag) < 160
    assert cli.main(['set-cel', 'demo']) == NOT_FOUND
    assert 'Did you mean set-cell?' in capsys.readouterr().err
    assert cli.main(['edit', 'demo']) == NOT_FOUND                         # another word for it, not the nearest spelling
    assert 'Did you mean replace?' in capsys.readouterr().err
    names = cli.COMMANDS + commands.NAMES + sync.NAMES + comments.NAMES + tools.NAMES
    assert set(cli.MEANT.values()) <= set(names) and not set(cli.MEANT) & set(names)


def test_no_revoke_address_anywhere():
    folder = os.path.dirname(auth.__file__)
    for name in os.listdir(folder):
        if name.endswith('.py'):
            with open(os.path.join(folder, name), encoding='utf-8') as f:
                assert '/revoke' not in f.read(), name


# -- doctor -------------------------------------------------------------------

def test_doctor_without_a_sign_in_names_the_next_command(home, google):
    code, out = call('doctor')
    assert code == ERROR
    last = out.strip().splitlines()[-1]
    assert last.startswith('FAIL token') and last.endswith('Run: gdoc.py auth')


def test_doctor_offers_the_client_file_it_sees(home, google):
    path = client_json(home / 'Downloads', google)
    code, out = call('doctor', '--account', 'work')
    assert out.strip().endswith('Run: gdoc.py auth --account work --client "%s"' % path)


def test_doctor_all_good(home, google):
    token_file(home, google)
    code, out = call('doctor')
    assert code == OK and 'FAIL' not in out and 'ok   api' in out
    assert google.gets == [(tools.PROBE, 'Bearer ' + TOKEN)]
    code, out = call('doctor', 'open')
    assert code == OK and '"Made up", can edit' in out
    assert TOKEN not in out and 'made-up-secret' not in out


@pytest.mark.parametrize('answer,doc,says', [
    ((403, DISABLED), None, 'flows/enableapi?apiid=docs.googleapis.com'),
    ((403, DISABLED), 'x', 'flows/enableapi'),
    ((403, 'The caller does not have permission'), 'x', 'FAIL document: No access'),
    ((404, 'Requested entity was not found.'), 'x', 'FAIL document: Document not found'),
    ((401, 'Invalid Credentials'), None, 'gdoc.py auth'),
])
def test_doctor_maps_googles_errors(home, google, answer, doc, says):
    token_file(home, google)
    google.default = answer
    code, out = call('doctor', *([doc] if doc else []))
    fails = [line for line in out.splitlines() if line.startswith('FAIL')]
    assert code == ERROR and len(fails) == 1 and says in fails[0]
    assert 'gdoc.py' in fails[0]


def test_doctor_read_only_document(home, google):
    token_file(home, google)
    code, out = call('doctor', 'view')
    assert code == ERROR and 'read only' in out


def test_doctor_a_dead_refresh_token(home, google):
    token_file(home, google, expiry='2000-01-01T00:00:00Z')
    google.token_status = 400
    code, out = call('doctor')
    assert code == ERROR and 'FAIL token' in out and 'gdoc.py auth' in out


@pytest.mark.parametrize('error,words', [
    ('invalid_client', 'The provided client secret is invalid.'),
    ('deleted_client', 'The OAuth client was deleted.'),
])
def test_a_dead_client_asks_for_a_new_file(home, google, monkeypatch, error, words):
    """`gdoc.py auth` alone would take the dead client from the token file again."""
    token_file(home, google, expiry='2000-01-01T00:00:00Z')
    google.token_status, google.token_error = 401, {'error': error, 'error_description': words}
    code, out = call('doctor')
    last = out.strip().splitlines()[-1]
    assert code == ERROR and words in last and '..' not in last and auth.CLIENTS_PAGE in last
    assert last.endswith('gdoc.py auth --client FILE')
    typed = io.StringIO()
    paste(monkeypatch, typed)
    with pytest.raises(GdocError) as caught:
        commands.run('auth', ['--no-browser'], out=typed)
    assert caught.value.message.endswith('gdoc.py auth --client FILE')


def test_doctor_wrong_permission_and_json(home, google):
    token_file(home, google, scopes=['https://www.googleapis.com/auth/calendar'])
    code, out = call('doctor', '--json')
    data = json.loads(out)
    assert code == ERROR and data['ok'] is False
    assert data['checks'][-1]['check'] == 'permission'


def test_doctor_demo_needs_nothing():
    code, out = call('doctor', 'demo')
    assert code == OK and 'no sign-in needed' in out


# -- alias --------------------------------------------------------------------

def test_alias_names_a_document():
    url = 'https://docs.google.com/document/d/abc_123/edit?tab=t.rollout'
    assert call('alias')[1].startswith('No aliases')
    assert call('alias', 'prd', url)[0] == OK
    assert cli.parse_doc('prd') == ('abc_123', 't.rollout')
    assert call('alias', 'prd2', 'prd')[0] == OK
    assert 'prd2 = ' + url in call('alias')[1]
    assert json.loads(call('alias', '--json')[1])['aliases']['prd'] == url
    assert call('alias', '--remove', 'prd')[0] == OK
    assert cli.parse_doc('prd') == ('prd', None)


@pytest.mark.parametrize('argv', [('demo', 'abc'), ('a/b', 'abc'), ('x', 'two words'),
                                  ('only-one',)])
def test_alias_refuses(argv):
    with pytest.raises(GdocError) as caught:
        call('alias', *argv)
    assert caught.value.code == NOT_FOUND


def test_a_command_takes_an_alias(capsys):
    call('alias', 'mine', 'demo')
    assert cli.main(['find', 'mine', 'two week']) == OK
    assert 'two week' in capsys.readouterr().out


# -- demo ---------------------------------------------------------------------

def test_demo_runs_with_no_account_and_twice(google, capsys):
    for _ in range(2):
        assert cli.main(['demo']) == OK
        out = capsys.readouterr().out
        assert out.count('(verified') == 3 and 'ERROR' not in out
        assert len(out.splitlines()) < 40
    assert not google.gets and not google.forms
    assert cli.main(['find', 'demo', 'three week pilot']) == OK
