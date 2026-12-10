from collections.abc import Iterator

import httpx
import pytest

from city_normalizer import CityNormalizer
from errors import CinemaSearchError, CityListUnavailableError
from models import MovieMetadata
from scrapers import KinoDeClient
from title_resolver import TitleResolver


@pytest.fixture(autouse=True)
def prevent_tmdb_requests(monkeypatch: pytest.MonkeyPatch) -> None:
    def unexpected_lookup(
        self: TitleResolver,
        user_input: str,
    ) -> MovieMetadata | None:
        raise AssertionError("These tests must not request TMDb metadata")

    monkeypatch.setattr(TitleResolver, "lookup_metadata", unexpected_lookup)


def _cinema_payload(
    timestamp: str = "2030-06-15T18:00:00Z",
) -> dict[str, object]:
    return {
        "movies": [{"id": 1, "title": "Example Movie"}],
        "showtimes": [
            {
                "movie": {"id": 1},
                "showtime": timestamp,
                "version": ["3D", "OV"],
            }
        ],
    }


def _http_client(
    *,
    failed_ids: set[str] | None = None,
    invalid_ids: set[str] | None = None,
    invalid_payload: object = None,
    overview_status: int = 200,
    requests: list[str] | None = None,
) -> httpx.Client:
    failures = failed_ids or set()
    invalid = invalid_ids or set()

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if requests is not None:
            requests.append(path)

        if path == "/api/cinema-program/entity":
            return httpx.Response(
                overview_status,
                json={
                    "cities": [{"spcId": "city-1", "name": "Frankfurt am Main"}],
                    "cinemas": [
                        {
                            "spcId": "a",
                            "name": "Astor",
                            "city": "Frankfurt am Main",
                        },
                        {
                            "spcId": "b",
                            "name": "CineStar",
                            "city": "Frankfurt am Main",
                        },
                    ],
                },
            )

        if path not in {"/api/cinema/a/", "/api/cinema/b/"}:
            raise AssertionError(f"Unexpected API request: {request.url}")

        cinema_id = path.rstrip("/").rsplit("/", 1)[-1]

        if cinema_id in failures:
            return httpx.Response(503)

        if cinema_id in invalid:
            return httpx.Response(200, json=invalid_payload)

        return httpx.Response(200, json=_cinema_payload())

    return httpx.Client(transport=httpx.MockTransport(handler))


@pytest.fixture
def cinema_client() -> Iterator[KinoDeClient]:
    with (
        _http_client() as http,
        KinoDeClient("Frankfurt am Main", http_client=http) as client,
    ):
        yield client


def test_scrapes_showtimes_and_converts_timezone(
    cinema_client: KinoDeClient,
) -> None:
    result = cinema_client.scrape_listings("Example Movie", "Frankfurt am Main")

    assert result.failed_cinemas == []
    assert len(result.listings) == 2
    assert {listing.cinema_name for listing in result.listings} == {
        "Astor",
        "CineStar",
    }

    for listing in result.listings:
        assert listing.language_version == "OV"
        assert listing.showtimes_by_date == {"2030-06-15": ["20:00"]}


def test_normalizes_city_and_fetches_overview_once() -> None:
    requests: list[str] = []

    with (
        _http_client(requests=requests) as http,
        KinoDeClient("  FRANKFURT AM MAIN  ", http_client=http) as client,
    ):
        result = client.scrape_listings("Example Movie", "Frankfurt am Main")

    assert len(result.listings) == 2
    assert requests.count("/api/cinema-program/entity") == 1
    assert requests.count("/api/cinema/a/") == 1
    assert requests.count("/api/cinema/b/") == 1


def test_partial_http_failure_keeps_successful_results() -> None:
    with (
        _http_client(failed_ids={"b"}) as http,
        KinoDeClient("Frankfurt am Main", http_client=http) as client,
    ):
        result = client.scrape_listings("Example Movie", "Frankfurt am Main")

    assert result.failed_cinemas == ["CineStar"]
    assert [listing.cinema_name for listing in result.listings] == ["Astor"]


def test_total_http_failure_raises_search_error() -> None:
    with (
        _http_client(failed_ids={"a", "b"}) as http,
        KinoDeClient("Frankfurt am Main", http_client=http) as client,
        pytest.raises(CinemaSearchError),
    ):
        client.scrape_listings("Example Movie", "Frankfurt am Main")


@pytest.mark.parametrize(
    "payload",
    [
        {"movies": []},
        {"movies": None, "showtimes": []},
        {
            "movies": [{"id": 1, "title": None}],
            "showtimes": [],
        },
        _cinema_payload("not-a-timestamp"),
        _cinema_payload("2030-06-15T18:00:00"),
    ],
)
def test_malformed_cinema_data_is_reported_as_partial_failure(
    payload: object,
) -> None:
    with (
        _http_client(invalid_ids={"b"}, invalid_payload=payload) as http,
        KinoDeClient("Frankfurt am Main", http_client=http) as client,
    ):
        result = client.scrape_listings("Example Movie", "Frankfurt am Main")

    assert result.failed_cinemas == ["CineStar"]
    assert [listing.cinema_name for listing in result.listings] == ["Astor"]


def test_all_malformed_cinema_responses_raise_search_error() -> None:
    with (
        _http_client(
            invalid_ids={"a", "b"},
            invalid_payload={"movies": []},
        ) as http,
        KinoDeClient("Frankfurt am Main", http_client=http) as client,
        pytest.raises(CinemaSearchError),
    ):
        client.scrape_listings("Example Movie", "Frankfurt am Main")


def test_kino_client_does_not_close_borrowed_http_client() -> None:
    with _http_client() as http:
        with KinoDeClient("Frankfurt am Main", http_client=http):
            pass

        assert not http.is_closed

    assert http.is_closed


def test_normalizer_does_not_close_borrowed_http_client() -> None:
    with _http_client() as http:
        with CityNormalizer(http_client=http) as normalizer:
            assert normalizer.get_city_names() == ["Frankfurt am Main"]

        assert not http.is_closed

    assert http.is_closed


def test_owned_kino_client_is_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    http = _http_client()

    def client_factory(**kwargs: object) -> httpx.Client:
        return http

    monkeypatch.setattr("scrapers.httpx.Client", client_factory)

    with KinoDeClient("Frankfurt am Main"):
        assert not http.is_closed

    assert http.is_closed


def test_owned_client_is_closed_when_initialization_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    http = _http_client(overview_status=503)

    def client_factory(**kwargs: object) -> httpx.Client:
        return http

    monkeypatch.setattr("scrapers.httpx.Client", client_factory)

    with pytest.raises(httpx.HTTPStatusError):
        KinoDeClient("Frankfurt am Main")

    assert http.is_closed


def test_owned_normalizer_client_is_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    http = _http_client()

    def client_factory(**kwargs: object) -> httpx.Client:
        return http

    monkeypatch.setattr("city_normalizer.httpx.Client", client_factory)

    with CityNormalizer() as normalizer:
        assert normalizer.get_city_names() == ["Frankfurt am Main"]

    assert http.is_closed


@pytest.mark.parametrize(
    "payload",
    [
        None,
        [],
        {},
        {"cities": None},
        {"cities": {}},
        {"cities": [None]},
        {"cities": [{}]},
        {"cities": [{"name": 123}]},
        {"cities": [{"name": "   "}]},
    ],
)
def test_normalizer_rejects_malformed_city_data(payload: object) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=payload)

    with (
        httpx.Client(transport=httpx.MockTransport(handler)) as http,
        CityNormalizer(http_client=http) as normalizer,
        pytest.raises(CityListUnavailableError),
    ):
        normalizer.get_city_names()


def test_normalizer_wraps_invalid_json() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            content=b"not valid JSON",
            headers={"content-type": "application/json"},
        )

    with (
        httpx.Client(transport=httpx.MockTransport(handler)) as http,
        CityNormalizer(http_client=http) as normalizer,
        pytest.raises(CityListUnavailableError),
    ):
        normalizer.get_city_names()


def test_normalizer_wraps_http_failure() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503)

    with (
        httpx.Client(transport=httpx.MockTransport(handler)) as http,
        CityNormalizer(http_client=http) as normalizer,
        pytest.raises(CityListUnavailableError),
    ):
        normalizer.get_city_names()


def test_normalizer_wraps_connection_failure() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("Connection failed", request=request)

    with (
        httpx.Client(transport=httpx.MockTransport(handler)) as http,
        CityNormalizer(http_client=http) as normalizer,
        pytest.raises(CityListUnavailableError),
    ):
        normalizer.get_city_names()


def test_same_name_cinemas_keep_distinct_ids_and_showtimes() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path

        if path == "/api/cinema-program/entity":
            return httpx.Response(
                200,
                json={
                    "cities": [
                        {
                            "spcId": "city-1",
                            "name": "Frankfurt am Main",
                        }
                    ],
                    "cinemas": [
                        {
                            "spcId": cinema_id,
                            "name": "Same Name Cinema",
                            "city": "Frankfurt am Main",
                        }
                        for cinema_id in ("a", "b")
                    ],
                },
            )

        if path == "/api/cinema/a/":
            return httpx.Response(
                200,
                json=_cinema_payload("2030-06-15T18:00:00Z"),
            )

        if path == "/api/cinema/b/":
            return httpx.Response(
                200,
                json=_cinema_payload("2030-06-15T19:00:00Z"),
            )

        raise AssertionError(f"Unexpected API request: {path}")

    with (
        httpx.Client(transport=httpx.MockTransport(handler)) as http,
        KinoDeClient("Frankfurt am Main", http_client=http) as client,
    ):
        result = client.scrape_listings("Example Movie", "Frankfurt am Main")

    assert result.failed_cinemas == []
    assert len(result.listings) == 2
    assert {listing.cinema_name for listing in result.listings} == {"Same Name Cinema"}
    assert {
        listing.cinema_id: listing.showtimes_by_date for listing in result.listings
    } == {
        "a": {"2030-06-15": ["20:00"]},
        "b": {"2030-06-15": ["21:00"]},
    }


def test_selected_movie_bypasses_original_query(
    cinema_client: KinoDeClient,
) -> None:
    selected_movie = MovieMetadata(
        tmdb_id=456,
        german_title="Example Movie",
    )

    result = cinema_client.scrape_listings(
        "an informal query",
        "Frankfurt am Main",
        selected_movie=selected_movie,
    )

    assert len(result.listings) == 2
    assert result.failed_cinemas == []


def test_selected_movie_is_not_replaced_by_available_title(
    cinema_client: KinoDeClient,
) -> None:
    selected_movie = MovieMetadata(
        tmdb_id=456,
        german_title="Example Movie: Part Three",
    )

    result = cinema_client.scrape_listings(
        "Example Movie",
        "Frankfurt am Main",
        selected_movie=selected_movie,
    )

    assert result.listings == []
    assert result.failed_cinemas == []
