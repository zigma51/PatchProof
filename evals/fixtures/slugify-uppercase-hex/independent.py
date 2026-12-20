import pytest
from slugify import slugify


@pytest.mark.parametrize('text, options, expected', [
    ('&#X42;', {'algorithm': 'modern'}, 'b'),
    ('&#x43; &#X44;', {'algorithm': 'modern'}, 'c-d'),
    ('&#Xe9;', {'algorithm': 'modern', 'allow_unicode': True}, 'é'),
    ('&#X110000; &#X45;', {'algorithm': 'modern'}, 'x110000-e'),
    ('&#X41;', {'algorithm': 'legacy'}, 'x41'),
    ('&#X41;', {'algorithm': 'modern', 'hexadecimal': False}, 'x41'),
    ('', {'algorithm': 'modern'}, ''),
])
def test_independent_cases(text, options, expected):
    assert slugify(text, **options) == expected
