from datetime import date

import httpx
import pytest

from errors import AmbiguousMovieError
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


def test_catalog_match_ignores_case_and_punctuation() -> None:
    def unexpected_request(request: httpx.Request) -> httpx.Response:
        pytest.fail(f"Unexpected metadata request: {request.url.path}")

    resolver = TitleResolver(
        api_key="test-key",
        transport=httpx.MockTransport(unexpected_request),
    )

    assert resolver.resolve_title(
        "dune part two",
        ["Dune: Part Two"],
    ) == ("Dune: Part Two", None)


@pytest.mark.parametrize(
    "available_titles",
    [
        ["Dune: Part Two"],
        ["Dune: Part Two", "Dune: Part Three"],
    ],
)
def test_original_title_does_not_select_a_different_sequel(
    available_titles: list[str],
) -> None:
    requests: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request.url.path)

        if request.url.path.endswith("/search/movie"):
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "id": 123,
                            "title": "Dune: Part Three",
                            "original_title": "Dune Messiah",
                        }
                    ]
                },
            )

        assert request.url.path.endswith("/movie/123/release_dates")
        return httpx.Response(200, json={"results": []})

    resolver = TitleResolver(
        api_key="test-key",
        transport=httpx.MockTransport(handler),
    )

    title, release_date = resolver.resolve_title("Dune Messiah", available_titles)

    assert title == "Dune: Part Three"
    assert release_date is None
    assert len(requests) == 2


def test_requested_sequel_is_not_replaced_by_catalog_sequel() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/search/movie")
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "id": 123,
                        "title": "Dune: Part Three",
                        "original_title": "Dune: Part Three",
                    }
                ]
            },
        )

    resolver = TitleResolver(
        api_key="test-key",
        transport=httpx.MockTransport(handler),
    )

    with pytest.raises(AmbiguousMovieError):
        resolver.resolve_title("Dune: Part Four", ["Dune: Part Two"])


def test_rejects_colliding_normalized_catalog_titles() -> None:
    resolver = TitleResolver(api_key="test-key")

    with pytest.raises(AmbiguousMovieError):
        resolver.resolve_title("AB", ["A-B", "AB"])


@pytest.mark.parametrize("empty_german_search", [False, True])
def test_english_title_resolves_to_german_cinema_title(
    empty_german_search: bool,
) -> None:
    german_movie = {
        "id": 123,
        "title": "Chihiros Reise ins Zauberland",
        "original_title": "千と千尋の神隠し",
    }

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path

        if path.endswith("/search/movie"):
            language = request.url.params["language"]
            assert request.url.params["query"] == "Spirited Away"

            if language == "de-DE":
                return httpx.Response(
                    200,
                    json={"results": ([] if empty_german_search else [german_movie])},
                )

            assert language == "en-US"
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "id": 123,
                            "title": "Spirited Away",
                            "original_title": "千と千尋の神隠し",
                        }
                    ]
                },
            )

        if path.endswith("/movie/123"):
            assert request.url.params["language"] == "de-DE"
            return httpx.Response(200, json=german_movie)

        assert path.endswith("/movie/123/release_dates")
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "iso_3166_1": "DE",
                        "release_dates": [
                            {
                                "type": 3,
                                "release_date": "2003-06-19T00:00:00Z",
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

    assert resolver.resolve_title(
        "Spirited Away",
        ["Chihiros Reise ins Zauberland"],
    ) == ("Chihiros Reise ins Zauberland", "2003-06-19")


@pytest.mark.parametrize(
    "english_results",
    [
        [
            {
                "id": 123,
                "title": "Spirited Away 2",
                "original_title": "Different Movie",
            }
        ],
        [
            {
                "id": 123,
                "title": "Spirited Away",
                "original_title": "First Movie",
            },
            {
                "id": 456,
                "title": "Spirited Away",
                "original_title": "Second Movie",
            },
        ],
    ],
)
def test_english_fallback_requires_one_exact_match(
    english_results: list[dict[str, str | int]],
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/search/movie")

        if request.url.params["language"] == "de-DE":
            return httpx.Response(200, json={"results": []})

        assert request.url.params["language"] == "en-US"
        return httpx.Response(200, json={"results": english_results})

    resolver = TitleResolver(
        api_key="test-key",
        transport=httpx.MockTransport(handler),
    )

    with pytest.raises(AmbiguousMovieError):
        resolver.lookup_metadata("Spirited Away")
