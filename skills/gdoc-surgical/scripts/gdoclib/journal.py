# python-ok: public skill, runs on strangers' machines with no build step; plugin directories reject binaries
"""The local cache folder."""
import os


def cache_dir():
    return os.environ.get('GDOC_SURGICAL_CACHE') or os.path.join(
        os.path.expanduser('~'), '.cache', 'gdoc-surgical')
