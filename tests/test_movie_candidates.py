from datetime import date

import httpx
import pytest

from errors import MetadataUnavailableError
from title_resolver import TitleResolver


def test_candidate_search_accepts_non_exact_titles() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/search/movie")
        assert request.url.params["query"] == "dune part 3"
        assert request.url.params["language"] == "de-DE"

        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "id": 123,
                        "title": "Dune: Part Three",
                        "original_title": "Dune: Part Three",
                        "release_date": "2030-12-10",
                    }
                ]
            },
        )

    resolver = TitleResolver(
        api_key="test-key",
        transport=httpx.MockTransport(handler),
    )

    candidates = resolver.search_candidates("  dune part 3  ")

    assert len(candidates) == 1
    assert candidates[0].tmdb_id == 123
    assert candidates[0].title == "Dune: Part Three"
    assert candidates[0].release_year == 2030


def test_candidates_preserve_remakes_and_deduplicate_ids() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "id": 1,
                        "title": "Example Movie",
                        "release_date": "1980-01-01",
                    },
                    {
                        "id": 2,
                        "title": "Example Movie",
                        "release_date": "",
                    },
                    {
                        "id": 1,
                        "title": "Example Movie",
                        "release_date": "1980-01-01",
                    },
                ]
            },
        )

    resolver = TitleResolver(
        api_key="test-key",
        transport=httpx.MockTransport(handler),
    )

    candidates = resolver.search_candidates("Example")

    assert [candidate.tmdb_id for candidate in candidates] == [1, 2]
    assert [candidate.release_year for candidate in candidates] == [
        1980,
        None,
    ]


def test_blank_candidate_search_does_not_request_metadata() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        pytest.fail("Blank searches must not make an HTTP request")

    resolver = TitleResolver(
        api_key="test-key",
        transport=httpx.MockTransport(handler),
    )

    assert resolver.search_candidates("   ") == []


def test_candidate_search_returns_empty_list_when_no_results() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"results": []})

    resolver = TitleResolver(
        api_key="test-key",
        transport=httpx.MockTransport(handler),
    )

    assert resolver.search_candidates("Unknown Movie") == []


@pytest.mark.parametrize("invalid_json", [False, True])
def test_candidate_search_wraps_external_failures(
    invalid_json: bool,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if invalid_json:
            return httpx.Response(200, content=b"not JSON")

        return httpx.Response(503)

    resolver = TitleResolver(
        api_key="test-key",
        transport=httpx.MockTransport(handler),
    )

    with pytest.raises(MetadataUnavailableError):
        resolver.search_candidates("Example")


def test_metadata_by_id_preserves_selected_movie() -> None:
    paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        paths.append(path)

        if path.endswith("/movie/456"):
            assert request.url.params["language"] == "de-DE"
            return httpx.Response(
                200,
                json={
                    "id": 456,
                    "title": "Ausgewählter Film",
                    "original_title": "Selected Movie",
                },
            )

        assert path.endswith("/movie/456/release_dates")
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "iso_3166_1": "DE",
                        "release_dates": [
                            {
                                "type": 4,
                                "release_date": "2030-01-01T00:00:00Z",
                            },
                            {
                                "type": 3,
                                "release_date": "2030-12-10T00:00:00Z",
                            },
                        ],
                    }
                ]
            },
        )

    resolver = TitleResolver(
        api_key="test-key",
        transport=httpx.MockTransport(handler),
    )

    metadata = resolver.lookup_metadata_by_id(456)

    assert metadata.tmdb_id == 456
    assert metadata.german_title == "Ausgewählter Film"
    assert metadata.german_theatrical_release_date == date(2030, 12, 10)
    assert len(paths) == 2
    assert all("/search/movie" not in path for path in paths)


def test_metadata_by_id_rejects_another_movie() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/movie/456")
        return httpx.Response(
            200,
            json={"id": 999, "title": "Wrong Movie"},
        )

    resolver = TitleResolver(
        api_key="test-key",
        transport=httpx.MockTransport(handler),
    )

    with pytest.raises(MetadataUnavailableError, match="inconsistent"):
        resolver.lookup_metadata_by_id(456)
