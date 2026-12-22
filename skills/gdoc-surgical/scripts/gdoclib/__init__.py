# python-ok: public skill, runs on strangers' machines with no build step; plugin directories reject binaries
"""Library of gdoc-surgical. The command line lives in ../gdoc.py."""
import argparse
import difflib
import re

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


def did_you_mean(word, options):
    near = difflib.get_close_matches(word, options, 1, 0.5)
    return ' Did you mean %s?' % near[0] if near else ''


class Parser(argparse.ArgumentParser):
    """A wrong flag gets one line with the nearest right one, not the whole usage."""

    def error(self, message):
        flags = [s for a in self._actions for s in a.option_strings if s.startswith('--')]
        wrong = re.search(r'unrecognized arguments: (--[\w-]+)', message)
        raise GdocError('%s: %s.%s All flags: %s --help' % (
            self.prog, message, did_you_mean(wrong.group(1), flags) if wrong else '', self.prog), NOT_FOUND)


def u16(text):
    """Length in UTF-16 code units, the unit Google Docs counts in."""
    return len(text) + sum(1 for ch in text if ch > '\uffff')


def short(text, limit=60):
    """One line, at most `limit` characters."""
    text = (text or '').replace('\n', ' / ').replace('\x0b', ' / ')
    return text if len(text) <= limit else text[:limit - 3] + '...'


def differ(a, b, limit=60):
    """Two long lines cut to the words that differ, with a little of what stands around them."""
    if max(len(a), len(b)) <= limit:
        return a, b
    left = 0
    while left < min(len(a), len(b)) and a[left] == b[left]:
        left += 1
    right = 0
    while right < min(len(a), len(b)) - left and a[-1 - right] == b[-1 - right]:
        right += 1
    start = a.rfind(' ', 0, max(left - 12, 0)) + 1 if left > 15 else 0

    def cut(text):
        end = text.find(' ', len(text) - right + 12) if right > 15 else -1
        end = len(text) if end < 0 else end
        shown = text[start:end]
        if len(shown) > 2 * limit:
            shown = shown[:2 * limit - 3] + '...'
        return ('...' if start else '') + shown + ('...' if end < len(text) else '')
    return cut(a), cut(b)


class Change(str):
    """An output line "WHERE: A -> B" that knows its own reverse, for undo."""

    def __new__(cls, head, was, new):
        line = str.__new__(cls, '%s"%s" -> "%s"' % (head, was, new))
        line.back = '%s"%s" -> "%s"' % (head, new, was)
        return line
