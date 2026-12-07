from itertools import permutations

import pytest

from models import LanguageVersion
from scrapers import parse_language_version


@pytest.mark.parametrize(
    ("labels", "expected"),
    [
        (["OV"], "OV"),
        (["ov"], "OV"),
        (["Originalversion"], "OV"),
        (["Originalfassung"], "OV"),
        (["3D", "OV"], "OV"),
        (["OV", "3D"], "OV"),
        (["OmU"], "OmU"),
        (["OV", "OmU"], "OmU"),
        (["Original mit Untertiteln"], "OmU"),
        (["OV", "deutsche Untertitel"], "OmU"),
        (["OmEU"], "OmEU"),
        (["OV", "englische Untertitel"], "OmEU"),
        (["OV", "English subtitles"], "OmEU"),
        (["OmU", "englische Untertitel"], "OmEU"),
        (["DE"], "DE"),
        (["Deutsch", "3D"], "DE"),
        (["Deutsche Fassung"], "DE"),
        (["Synchronfassung"], "DE"),
        ([], "Unknown"),
        (["3D"], "Unknown"),
        (["Untertitel"], "Unknown"),
        (["English subtitles"], "Unknown"),
        (["Preview"], "Unknown"),
        (["DE", "OV"], "Unknown"),
    ],
)
def test_parse_language_version(
    labels: list[str],
    expected: LanguageVersion,
) -> None:
    assert parse_language_version(labels) == expected


@pytest.mark.parametrize(
    ("labels", "expected"),
    [
        (["3D", "OV", "OmU"], "OmU"),
        (["3D", "OV", "englische Untertitel"], "OmEU"),
        (["3D", "DE", "OV"], "Unknown"),
    ],
)
def test_label_order_does_not_change_classification(
    labels: list[str],
    expected: LanguageVersion,
) -> None:
    for ordering in permutations(labels):
        assert parse_language_version(ordering) == expected
