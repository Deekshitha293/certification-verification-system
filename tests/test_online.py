"""Live checks against the real issuers. Run with: pytest -m online"""

import pytest

from certverify.net import Fetcher
from certverify.platforms import NOT_FOUND, udemy


@pytest.mark.online
def test_udemy_unknown_id_is_not_found():
    result = udemy.lookup(Fetcher(), "UC-00000000-0000-0000-0000-000000000000")
    assert result.status == NOT_FOUND
