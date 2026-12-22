# python-ok: public skill, runs on strangers' machines with no build step; plugin directories reject binaries
"""Google sign-in with the standard library only.

Tokens are JSON files in the config folder. This module never calls a revoke
endpoint. To forget an account, delete its file.
"""
import json
import os
import sys
import time

from . import ERROR, NOT_FOUND, GdocError

DOCS_SCOPE = 'https://www.googleapis.com/auth/documents'
DRIVE_SCOPE = 'https://www.googleapis.com/auth/drive'
AUTH_URI = 'https://accounts.google.com/o/oauth2/v2/auth'
TOKEN_URI = 'https://oauth2.googleapis.com/token'
CLIENTS_PAGE = 'https://console.cloud.google.com/auth/clients'
# The client file itself is dead: signing in again with the saved one can only fail again.
DEAD_CLIENT = ('invalid_client', 'deleted_client')


def config_dir():
    return os.environ.get('GDOC_SURGICAL_HOME') or os.path.join(
        os.path.expanduser('~'), '.config', 'gdoc-surgical')


def token_path(args):
    if getattr(args, 'token', None):
        return args.token
    if os.environ.get('GDOC_SURGICAL_TOKEN'):
        return os.environ['GDOC_SURGICAL_TOKEN']
    return os.path.join(config_dir(), '%s.json' % (getattr(args, 'account', None) or 'default'))


def write_private(path, data):
    """Write a JSON file that only the owner can read, replacing it atomically."""
    folder = os.path.dirname(os.path.abspath(path))
    os.makedirs(folder, exist_ok=True)
    tmp = '%s.%d.tmp' % (path, os.getpid())
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as f:
        json.dump(data, f)
    os.replace(tmp, path)


def post_form(url, fields, timeout=30):
    """POST an x-www-form-urlencoded body to Google's token endpoint."""
    import urllib.error
    import urllib.parse
    import urllib.request
    if not url.startswith(('https://', 'http://127.0.0.1:')):
        raise GdocError('The token_uri must start with https://')
    request = urllib.request.Request(url, data=urllib.parse.urlencode(fields).encode('ascii'))
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode('utf-8'))
    except urllib.error.HTTPError as exc:
        try:
            detail = json.loads(exc.read().decode('utf-8'))
        except ValueError:
            detail = {}
        why = str(detail.get('error_description') or detail.get('error') or exc.code).rstrip('.')
        if detail.get('error') in DEAD_CLIENT:
            raise GdocError('Google no longer accepts this OAuth client: %s. Download the JSON of a '
                            'new "Desktop app" client from %s, then run: gdoc.py auth --client FILE'
                            % (why, CLIENTS_PAGE))
        raise GdocError('Google refused the sign-in: %s. Run: gdoc.py auth' % why)
    except (urllib.error.URLError, OSError) as exc:
        raise GdocError('Cannot reach Google to sign in: %s' % getattr(exc, 'reason', exc))


def _expired(expiry):
    """True when an ISO expiry is past, or close to it."""
    if not expiry:
        return False
    import calendar
    try:
        when = calendar.timegm(time.strptime(expiry[:19], '%Y-%m-%dT%H:%M:%S'))
    except ValueError:
        return False
    return when - time.time() < 60


def _stamp(seconds_from_now):
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(time.time() + seconds_from_now))


class FileToken(object):
    """A token file written by this tool, version 1 or google-auth."""

    def __init__(self, path):
        self.path = path
        self.data = None

    def load(self):
        if self.data is None:
            if not os.path.exists(self.path):
                raise GdocError('No token at %s. Run: gdoc.py auth' % self.path)
            try:
                with open(self.path, encoding='utf-8') as f:
                    self.data = json.load(f)
            except ValueError:
                raise GdocError('The token file %s is not JSON. Run: gdoc.py auth' % self.path)
        return self.data

    @property
    def scopes(self):
        scopes = self.load().get('scopes') or []
        return scopes.split() if isinstance(scopes, str) else scopes

    def token(self):
        data = self.load()
        if not data.get('token') or _expired(data.get('expiry')):
            self.refresh()
        return self.data['token']

    def refresh(self):
        data = self.load()
        missing = [k for k in ('refresh_token', 'client_id', 'client_secret') if not data.get(k)]
        if missing:
            raise GdocError('The token at %s cannot be refreshed. Run: gdoc.py auth' % self.path)
        reply = post_form(data.get('token_uri') or TOKEN_URI, {
            'grant_type': 'refresh_token', 'refresh_token': data['refresh_token'],
            'client_id': data['client_id'], 'client_secret': data['client_secret']})
        data['token'] = reply['access_token']
        data['expiry'] = _stamp(int(reply.get('expires_in', 3600)))
        write_private(self.path, data)

    def headers(self):
        return {}


class PlainToken(object):
    """An access token handed in from outside. It cannot be refreshed."""

    scopes = []

    def __init__(self, value, extra=None):
        self.value = value
        self.extra = extra or {}

    def token(self):
        return self.value

    def refresh(self):
        raise GdocError('Google rejected the access token. Get a new one and run again.')

    def headers(self):
        return self.extra


def gcloud_token():
    import shutil
    import subprocess
    exe = shutil.which('gcloud')
    if not exe:
        raise GdocError('gcloud is not installed or not on PATH. Run: gdoc.py auth')
    try:
        done = subprocess.run([exe, 'auth', 'print-access-token'], capture_output=True,
                              text=True, timeout=60)
    except subprocess.TimeoutExpired:
        raise GdocError('gcloud did not answer within 60 seconds.')
    if done.returncode:
        raise GdocError('gcloud gave no token. Run: gcloud auth login --enable-gdrive-access')
    extra = {}
    if os.environ.get('GDOC_PROJECT'):
        extra['x-goog-user-project'] = os.environ['GDOC_PROJECT']
    return PlainToken(done.stdout.strip(), extra)


def provider(args):
    if getattr(args, 'auth', None) == 'gcloud':
        return gcloud_token()
    explicit = getattr(args, 'token', None) or (
        getattr(args, 'account', None) not in (None, 'default'))
    if os.environ.get('GDOC_ACCESS_TOKEN') and not explicit:
        return PlainToken(os.environ['GDOC_ACCESS_TOKEN'])
    return FileToken(token_path(args))


# -- sign-in ------------------------------------------------------------------

SETUP_STEPS = """You need a Google OAuth client file once. Five steps:
 1. Create a project:      https://console.cloud.google.com/projectcreate
 2. Enable the Docs API:   https://console.cloud.google.com/flows/enableapi?apiid=docs.googleapis.com
 3. Set up consent screen: https://console.cloud.google.com/auth/branding
 4. Create a client, type "Desktop app": %s
 5. Download its JSON file.""" % CLIENTS_PAGE


def downloads_dir():
    return os.path.join(os.path.expanduser('~'), 'Downloads')


def wait_for_client(folder, seconds, since=None, sleep=time.sleep):
    """The next client_secret*.json that appears in `folder`."""
    since = time.time() if since is None else since
    deadline = time.time() + seconds
    while True:
        try:
            names = os.listdir(folder)
        except OSError:
            names = []
        for name in names:
            path = os.path.join(folder, name)
            if name.startswith('client_secret') and name.endswith('.json') \
                    and os.path.getmtime(path) >= since - 1:
                try:
                    with open(path, encoding='utf-8') as f:
                        json.load(f)
                    return path
                except (ValueError, OSError):
                    pass  # still downloading
        if time.time() >= deadline:
            return None
        sleep(2)


def read_client(path):
    try:
        with open(path, encoding='utf-8') as f:
            data = json.load(f)
        client = data.get('installed') or data.get('web') or data
        client['client_id'], client['client_secret']
    except (OSError, ValueError, KeyError, AttributeError):
        raise GdocError('%s is not an OAuth client file. Download the "Desktop app" JSON.' % path)
    return client


def saved_client(path):
    """The client of an earlier sign-in, so signing in again needs no file."""
    try:
        with open(path, encoding='utf-8') as f:
            data = json.load(f)
        if data.get('client_id') and data.get('client_secret'):
            return dict((k, data[k]) for k in ('client_id', 'client_secret', 'token_uri')
                        if data.get(k))
    except (OSError, ValueError, AttributeError):
        pass
    return None


def pkce():
    import base64
    import hashlib
    verifier = base64.urlsafe_b64encode(os.urandom(48)).rstrip(b'=').decode('ascii')
    challenge = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode('ascii')).digest()).rstrip(b'=').decode('ascii')
    return verifier, challenge


def read_redirect(address, state):
    """The code from the address Google redirected to."""
    import urllib.parse
    query = urllib.parse.parse_qs(urllib.parse.urlparse(address.strip()).query)
    if query.get('error'):
        raise GdocError('Google said: %s. Nothing was saved.' % query['error'][0])
    if query.get('state', [''])[0] != state:
        raise GdocError('The address has the wrong state value. Run gdoc.py auth again.')
    if not query.get('code'):
        raise GdocError('The address holds no code. Paste the whole address from the browser.')
    return query['code'][0]


def sign_in(args, out=sys.stdout):
    """The loopback flow with PKCE and state. Writes the token file."""
    import urllib.parse
    from http.server import BaseHTTPRequestHandler, HTTPServer

    path = args.client or args.credentials
    if not path and os.path.exists('client_secret.json'):
        path = 'client_secret.json'
    if path and not os.path.exists(path):
        raise GdocError('No OAuth client file at %s. Run gdoc.py auth with no --client to '
                        'see the setup steps.' % path, ERROR)
    client = None if path else saved_client(token_path(args))
    # An agent's command must come back at once: only a person at a terminal is kept waiting.
    patient = args.wait is not None or getattr(sys.stdin, 'isatty', lambda: False)()
    wait = 600 if args.wait is None else args.wait
    if not path and not client:
        path = wait_for_client(downloads_dir(), 0, time.time() - 3600)
    if not path and not client:
        out.write(SETUP_STEPS + '\n')
        if patient:
            out.write('Waiting up to %d minutes for client_secret*.json in %s ...\n' % (wait // 60, downloads_dir()))
        out.flush()
        path = wait_for_client(downloads_dir(), wait) if patient else None
        if not path:
            raise GdocError('%s Run gdoc.py auth again when the file is in %s, or: gdoc.py auth --client FILE' % (
                'No client file arrived.' if patient else 'No client file yet.', downloads_dir()), NOT_FOUND)
    if path:
        out.write('Using the client file %s\n' % path)
    client = client or read_client(path)
    scopes = [DOCS_SCOPE] + ([DRIVE_SCOPE] if args.with_comments else [])
    if args.with_comments:
        out.write('--with-comments also asks for full Drive access, because the comments API '
                  'needs it.\n')
    verifier, challenge = pkce()
    state = pkce()[0][:32]
    got = {}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if 'code=' in self.path or 'error=' in self.path:
                got['path'] = self.path
            self.send_response(200)
            self.send_header('Content-Type', 'text/plain; charset=utf-8')
            self.end_headers()
            self.wfile.write(b'gdoc-surgical: you can close this tab.')

        def log_message(self, *_):
            pass

    server = HTTPServer(('127.0.0.1', 0), Handler)
    redirect = 'http://127.0.0.1:%d' % server.server_address[1]
    url = (client.get('auth_uri') or AUTH_URI) + '?' + urllib.parse.urlencode({
        'response_type': 'code', 'client_id': client['client_id'], 'redirect_uri': redirect,
        'scope': ' '.join(scopes), 'state': state, 'code_challenge': challenge,
        'code_challenge_method': 'S256', 'access_type': 'offline', 'prompt': 'consent'})
    try:
        if args.no_browser:
            out.write('Open this link, allow access, then paste the address the browser ends '
                      'on (it may show an error page, that is fine):\n%s\n' % url)
            out.flush()
            address = sys.stdin.readline()
        else:
            import webbrowser
            out.write('Opening the browser. If nothing opens, visit:\n%s\n' % url)
            out.flush()
            webbrowser.open(url)
            server.timeout = 5
            deadline = time.time() + wait
            while 'path' not in got and time.time() < deadline:
                server.handle_request()
            if 'path' not in got:
                raise GdocError('No sign-in arrived. On a remote machine use: gdoc.py auth '
                                '--no-browser')
            address = redirect + got['path']
    finally:
        server.server_close()
    token_uri = client.get('token_uri') or TOKEN_URI
    reply = post_form(token_uri, {
        'grant_type': 'authorization_code', 'code': read_redirect(address, state),
        'client_id': client['client_id'], 'client_secret': client['client_secret'],
        'redirect_uri': redirect, 'code_verifier': verifier})
    target = token_path(args)
    write_private(target, {
        'token': reply['access_token'], 'refresh_token': reply.get('refresh_token'),
        'token_uri': token_uri, 'client_id': client['client_id'],
        'client_secret': client['client_secret'],
        'scopes': reply.get('scope', ' '.join(scopes)).split(),
        'expiry': _stamp(int(reply.get('expires_in', 3600)))})
    out.write('OK token saved to %s\nCheck it: gdoc.py doctor DOC\n' % target)
