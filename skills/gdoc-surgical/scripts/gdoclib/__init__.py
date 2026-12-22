# python-ok: public skill, runs on strangers' machines with no build step; plugin directories reject binaries
"""Library of gdoc-surgical. The command line lives in ../gdoc.py."""

__version__ = '2.0.0'

# Exit codes
OK = 0
ERROR = 1
NOT_FOUND = 2    # nothing matched, --expect mismatch, wrong usage
AMBIGUOUS = 3    # several matches, nothing written
CONFLICT = 4     # push or undo refused because of other edits


class GdocError(Exception):
    """An expected problem. The message is one or two lines for the user."""

    def __init__(self, message, code=ERROR):
        Exception.__init__(self, message)
        self.message = message
        self.code = code


def u16(text):
    """Length in UTF-16 code units, the unit Google Docs counts in."""
    return len(text) + sum(1 for ch in text if ch > '\uffff')


def short(text, limit=60):
    """One line, at most `limit` characters."""
    text = (text or '').replace('\n', ' / ').replace('\x0b', ' / ')
    return text if len(text) <= limit else text[:limit - 3] + '...'
