import pytest

from app.phone import normalize_phone


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("+380 (67) 123-45-67", "380671234567"),
        ("0671234567", "380671234567"),
        ("671234567", "380671234567"),
        ("80671234567", "380671234567"),
        ("", None),
        (None, None),
    ],
)
def test_normalize_phone(raw, expected):
    assert normalize_phone(raw) == expected
