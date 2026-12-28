from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import pytest
from streamlit.testing.v1 import AppTest

from demo_backend import DemoBackend
from models import ScheduleStatus


@pytest.fixture(autouse=True)
def block_http(monkeypatch: pytest.MonkeyPatch) -> None:
    def reject_request(
        self: httpx.Client,
        request: httpx.Request,
        **kwargs: object,
    ) -> httpx.Response:
        pytest.fail(f"Demo attempted an HTTP request: {request.url.host}")

    monkeypatch.setattr(httpx.Client, "send", reject_request)


@pytest.fixture
def backend() -> DemoBackend:
    def fixed_clock() -> datetime:
        return datetime(
            2030,
            6,
            15,
            12,
            0,
            tzinfo=ZoneInfo("Europe/Berlin"),
        )

    return DemoBackend(clock=fixed_clock)


def test_demo_suggestions(backend: DemoBackend) -> None:
    assert len(backend.search_candidates("lighthouse")) == 2
    assert [
        candidate.tmdb_id for candidate in backend.search_candidates("orbit 3")
    ] == [900003]
    assert backend.search_candidates("unknown title") == []
    assert backend.search_candidates("  ") == []


@pytest.mark.parametrize(
    ("movie_id", "city", "expected_status"),
    [
        (900001, "Berlin", "ok"),
        (900003, "Berlin", "upcoming"),
        (900004, "Berlin", "ok"),
        (900004, "München", "no_screenings"),
        (900005, "Berlin", "ok"),
        (900006, "Berlin", "past"),
    ],
)
def test_demo_scenarios_use_real_agent(
    backend: DemoBackend,
    movie_id: int,
    city: str,
    expected_status: ScheduleStatus,
) -> None:
    metadata = backend.lookup_metadata_by_id(movie_id)
    schedule = backend.search_movie_in_city(city, metadata)

    assert schedule.status == expected_status
    assert schedule.movie_name == metadata.german_title

    if expected_status == "ok":
        assert {listing.language_version for listing in schedule.listings} == {
            "OV",
            "OmU",
            "OmEU",
        }
        assert all(listing.cinema_url is None for listing in schedule.listings)


def test_demo_partial_coverage(backend: DemoBackend) -> None:
    metadata = backend.lookup_metadata_by_id(900005)

    schedule = backend.search_movie_in_city("Berlin", metadata)

    assert schedule.failed_cinemas == ["Demo Studiokino"]
    assert schedule.listings


def test_demo_app_exact_search_without_http(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("KINO_MODE", "demo")
    monkeypatch.delenv("TMDB_API_KEY", raising=False)

    app_path = Path(__file__).resolve().parents[1] / "streamlit_app.py"
    app = AppTest.from_file(app_path, default_timeout=15).run()

    assert not app.exception

    app.text_input[0].input("The Last Lighthouse").run()
    app.button(key="btn_berlin").click().run()
    app.button(key="search_showtimes").click().run()

    assert not app.exception
    assert not app.error
    assert any("The Last Lighthouse" in heading.value for heading in app.subheader)
    assert {tab.label for tab in app.tabs} == {
        "🎥 OV",
        "📄 OmU",
        "📄 OmEU",
    }


@pytest.mark.parametrize(
    "city",
    ["Berlin", "Frankfurt am Main", "München"],
)
def test_demo_versions_have_distinct_schedules(
    backend: DemoBackend,
    city: str,
) -> None:
    metadata = backend.lookup_metadata_by_id(900001)
    schedule = backend.search_movie_in_city(city, metadata)

    signatures = {
        tuple(
            (day, tuple(times))
            for day, times in sorted(listing.showtimes_by_date.items())
        )
        for listing in schedule.listings
    }

    assert schedule.status == "ok"
    assert len(schedule.listings) == 3
    assert len(signatures) == 3


def test_demo_cities_have_distinct_ov_schedules(
    backend: DemoBackend,
) -> None:
    metadata = backend.lookup_metadata_by_id(900001)
    signatures: set[tuple[tuple[str, tuple[str, ...]], ...]] = set()

    for city in backend.get_city_names():
        schedule = backend.search_movie_in_city(city, metadata)
        ov_listing = next(
            listing for listing in schedule.listings if listing.language_version == "OV"
        )
        signatures.add(
            tuple(
                (day, tuple(times))
                for day, times in sorted(ov_listing.showtimes_by_date.items())
            )
        )

    assert len(signatures) == 3
