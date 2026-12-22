# python-ok: public skill, runs on strangers' machines with no build step; plugin directories reject binaries
"""The two back ends: Google over HTTPS, and the local emulator."""
import json
import time

from . import CONFLICT, ERROR, NOT_FOUND, GdocError

DOCS = 'https://docs.googleapis.com/v1/documents'
DRIVE = 'https://www.googleapis.com/drive/v3/files'

_TAB = ('tabProperties(tabId,title,index),documentTab(body/content,headers,footers,footnotes,'
        'lists,inlineObjects)')


def _tab_fields(depth):
    if depth == 0:
        return _TAB + ',childTabs'
    return _TAB + ',childTabs(%s)' % _tab_fields(depth - 1)


FIELDS = 'documentId,title,revisionId,tabs(%s)' % _tab_fields(2)


class ApiError(GdocError):
    def __init__(self, status, message, code=ERROR):
        GdocError.__init__(self, message, code)
        self.status = status


class StaleRevision(ApiError):
    """The document changed after it was read. Nothing was written."""


def explain(status, detail, doc_id=''):
    """One plain line for an error from Google."""
    low = detail.lower()
    if status == 400 and 'revision' in low:
        return StaleRevision(status, 'The document changed while writing.', CONFLICT)
    if status == 403 and ('has not been used' in low or 'is disabled' in low
                          or 'service_disabled' in low):
        api = 'drive.googleapis.com' if 'drive' in low else 'docs.googleapis.com'
        return ApiError(status, 'The API is not enabled in your Google project. Enable it: '
                        'https://console.cloud.google.com/flows/enableapi?apiid=%s' % api)
    if status == 403 and ('scope' in low or 'insufficient authentication' in low):
        return ApiError(status, 'The sign-in does not allow this. Run: gdoc.py auth '
                        '(add --with-comments for comments)')
    if status == 403:
        return ApiError(status, 'No access to this document. Ask the owner to share it with '
                        'edit rights, or use --account NAME for another account.')
    if status == 404:
        return ApiError(status, 'Document not found: %s. Check the link and the account.'
                        % doc_id, NOT_FOUND)
    if status == 401:
        return ApiError(status, 'Google rejected the sign-in. Run: gdoc.py auth')
    if status == 429:
        return ApiError(status, 'Google rate limit reached. Wait a minute, then run again.')
    if status >= 500:
        return ApiError(status, 'Google answered %d. A write may or may not have happened: '
                        'run gdoc.py diff DOC before you retry.' % status)
    return ApiError(status, 'Google refused the request (%d): %s' % (status, detail[:300]))


class HttpApi(object):
    def __init__(self, provider, opener=None, sleep=time.sleep):
        self.provider = provider
        self.sleep = sleep
        self.opener = opener
        self.calls = 0

    def _send(self, method, url, body, headers):
        """(status, text, retry_after). Replaced in tests."""
        import urllib.error
        import urllib.request
        request = urllib.request.Request(url, data=body, headers=headers, method=method)
        opener = self.opener or urllib.request.urlopen
        try:
            with opener(request, timeout=60) as response:
                return response.getcode(), response.read().decode('utf-8'), None
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read().decode('utf-8', 'replace'), exc.headers.get('Retry-After')
        except (urllib.error.URLError, OSError) as exc:
            raise ApiError(0, 'No connection to Google (%s). If this was a write, run gdoc.py '
                           'diff DOC before you retry.' % getattr(exc, 'reason', exc))

    def request(self, method, url, params=None, payload=None, doc_id=''):
        import urllib.parse
        if params:
            url += '?' + urllib.parse.urlencode(params)
        body = None if payload is None else json.dumps(payload).encode('utf-8')
        refreshed = False
        attempt = 0
        while True:
            headers = dict(self.provider.headers())
            headers['Authorization'] = 'Bearer ' + self.provider.token()
            if body is not None:
                headers['Content-Type'] = 'application/json; charset=utf-8'
            self.calls += 1
            status, text, retry_after = self._send(method, url, body, headers)
            if status < 300:
                return json.loads(text) if text else {}
            if status == 401 and not refreshed:
                refreshed = True
                self.provider.refresh()
                continue
            # A read can be repeated. A write is repeated only after 429,
            # which means Google did not run it.
            if attempt < 3 and (status == 429 or (method == 'GET' and status >= 500)):
                try:
                    wait = min(float(retry_after), 60.0)
                except (TypeError, ValueError):
                    wait = 2.0 ** attempt
                self.sleep(wait)
                attempt += 1
                continue
            try:
                detail = json.loads(text)['error']
                detail = '%s %s' % (detail.get('message', ''), json.dumps(detail.get('details', '')))
            except (ValueError, KeyError, TypeError, AttributeError):
                detail = text
            raise explain(status, detail, doc_id)

    def get(self, doc_id):
        return self.request('GET', '%s/%s' % (DOCS, doc_id), {
            'includeTabsContent': 'true', 'suggestionsViewMode': 'SUGGESTIONS_INLINE',
            'fields': FIELDS}, doc_id=doc_id)

    def batch_update(self, doc_id, requests, write_control):
        return self.request('POST', '%s/%s:batchUpdate' % (DOCS, doc_id),
                            payload={'requests': requests, 'writeControl': write_control},
                            doc_id=doc_id)

    def comments(self, doc_id):
        out, page = [], None
        while True:
            params = {'pageSize': 100, 'includeDeleted': 'true', 'fields':
                      'nextPageToken,comments(id,createdTime,content,quotedFileContent,author/displayName,'
                      'resolved,deleted,replies(id,content,author/displayName,action,deleted))'}
            if page:
                params['pageToken'] = page
            reply = self.request('GET', '%s/%s/comments' % (DRIVE, doc_id), params, doc_id=doc_id)
            out.extend(reply.get('comments', []))
            page = reply.get('nextPageToken')
            if not page:
                return out

    def reply(self, doc_id, comment_id, text, resolve):
        payload = {'content': text} if text else {}
        if resolve:
            payload['action'] = 'resolve'
        return self.request('POST', '%s/%s/comments/%s/replies' % (DRIVE, doc_id, comment_id),
                            {'fields': 'id'}, payload, doc_id=doc_id)


class EmulatorApi(object):
    def __init__(self, service):
        self.service = service

    @property
    def calls(self):
        return len(self.service.calls)

    def _run(self, fn, doc_id):
        from .emulator import EmuError
        try:
            return fn()
        except EmuError as exc:
            raise explain(exc.status, exc.message, doc_id)

    def get(self, doc_id):
        return self._run(lambda: self.service.get(doc_id), doc_id)

    def batch_update(self, doc_id, requests, write_control):
        return self._run(lambda: self.service.batch_update(doc_id, requests, write_control),
                         doc_id)

    def comments(self, doc_id):
        import copy
        return self._run(lambda: copy.deepcopy(self.service.doc(doc_id).data['comments']), doc_id)

    def reply(self, doc_id, comment_id, text, resolve):
        def run():
            doc = self.service.doc(doc_id)
            for c in doc.data['comments']:
                if c['id'] == comment_id:
                    c['replies'].append({'id': 'r%d' % (len(c['replies']) + 1), 'content': text,
                                         'author': {'displayName': 'You'}})
                    c['resolved'] = c.get('resolved') or resolve
            self.service.save(doc)
            return {'id': 'r'}

        return self._run(run, doc_id)
