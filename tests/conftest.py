# python-ok: public skill, runs on strangers' machines with no build step; plugin directories reject binaries
import itertools

import pytest

_numbers = itertools.count()


@pytest.fixture
def doc_id():
    """A document id of its own, so journals do not meet."""
    return 'doc%d' % next(_numbers)
