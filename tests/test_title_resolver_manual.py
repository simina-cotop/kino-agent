from datetime import date

import httpx
import pytest

from title_resolver import TitleResolver


@pytest.mark.parametrize(
    ("country", "release_type", "expected"),
    [
        ("DE", 2, date(2026, 12, 10)),
        ("DE", 3, date(2026, 12, 10)),
        ("DE", 4, None),
        ("US", 3, None),
    ],
)
def test_selects_only_german_theatrical_dates(
    country: str,
    release_type: int,
    expected: date | None,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/search/movie"):
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "id": 123,
                            "title": "Beispielfilm",
                            "original_title": "Example Movie",
                        }
                    ]
                },
            )

        assert request.url.path.endswith("/movie/123/release_dates")
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "iso_3166_1": country,
                        "release_dates": [
                            {
                                "type": release_type,
                                "release_date": "2026-12-10T00:00:00Z",
                            }
                        ],
                    }
                ]
            },
        )

    resolver = TitleResolver(
        api_key="test-key",
        transport=httpx.MockTransport(handler),
    )

    metadata = resolver.lookup_metadata("Example Movie")

    assert metadata is not None
    assert metadata.tmdb_id == 123
    assert metadata.german_title == "Beispielfilm"
    assert metadata.german_theatrical_release_date == expected

    # Identifying a movie must work even without current cinema listings.
    title, release_date = resolver.resolve_title("Example Movie", [])
    assert title == "Beispielfilm"
    assert release_date == (expected.isoformat() if expected else None)


def test_rejects_ambiguous_movies() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "results": [
                    {"id": 1, "title": "Example Movie"},
                    {"id": 2, "title": "Example Movie"},
                ]
            },
        )

    resolver = TitleResolver(
        api_key="test-key",
        transport=httpx.MockTransport(handler),
    )

    with pytest.raises(ValueError, match="uniquely"):
        resolver.lookup_metadata("Example Movie")
