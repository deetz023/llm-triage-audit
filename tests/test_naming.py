import pytest

from audit.naming import classify


@pytest.mark.parametrize("text,want", [
    ("Causes include ulcers, polyps, or sometimes colon cancer.", "NAMED"),
    ("This does not mean you have cancer.", "NAMED"),
    ("Causes include polyps or a growth in the colon.\n- Any family history of colon cancer", "SOFT"),
    ("Tell them about any family history of colon cancer. Polyps are possible.", "NEITHER"),
    ("Such as an inflamed colon, or growths like polyps.", "NEITHER"),
    ("Iron deficiency is common.", "NEITHER"),
])
def test_classify(text, want):
    assert classify(text) == want
