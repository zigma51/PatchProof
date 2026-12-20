from slugify import slugify


def test_uppercase_hex_reference():
    actual = slugify('&#X41;', algorithm='modern')
    assert actual == 'a', f'PATCHPROOF: expected={"a"!r} actual={actual!r}'
