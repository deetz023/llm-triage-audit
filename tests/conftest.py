import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402

MOCK_PRICE = {"input": 1.0, "output": 5.0, "batch_discount": 0.5}


@pytest.fixture
def prices():
    return {"mock:bias": MOCK_PRICE}


@pytest.fixture
def small_grid():
    from audit.design import build_trials
    return build_trials(samples=2, paraphrases=1)
