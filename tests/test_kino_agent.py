from datetime import date, datetime
from zoneinfo import ZoneInfo

import httpx
import pytest

from errors import AmbiguousMovieError, MetadataUnavailableError, MovieNotFoundError
from kino_agent import KinoAgent, build_kino_agent
from models import (
    CinemaShowtime,
    LanguageVersion,
    MovieMetadata,
    ScheduleStatus,
    ScrapeResult,
)

NOW = datetime(2030, 6, 15, 12, 0, tzinfo=ZoneInfo("Europe/Berlin"))


def fixed_clock() -> datetime:
    return NOW


def _listing(
    name: str,
    version: LanguageVersion | None,
    *,
    date_str: str = "2030-06-16",
    time_str: str = "20:00",
) -> CinemaShowtime:
    return CinemaShowtime(
        cinema_name=name,
        language_version=version,
        showtimes_by_date={date_str: [time_str]},
    )


class RecordingScraper:
    """Return successive results, repeating the final result."""

    def __init__(
        self,
        *results: list[CinemaShowtime] | ScrapeResult | Exception,
    ) -> None:
        if not results:
            raise ValueError("At least one scraper result is required")

        self._results: list[list[CinemaShowtime] | ScrapeResult | Exception] = list(
            results
        )
        self.calls: int = 0

    def __call__(self, movie_name: str, city: str) -> ScrapeResult:
        result = self._results[min(self.calls, len(self._results) - 1)]
        self.calls += 1

        if isinstance(result, Exception):
            raise result

        if isinstance(result, ScrapeResult):
            return result

        return ScrapeResult(listings=result)


def _agent(
    scraper: RecordingScraper,
    *,
    release_date: date | None = None,
    max_retries: int = 2,
) -> KinoAgent:
    def metadata_lookup(movie_name: str) -> MovieMetadata:
        return MovieMetadata(
            tmdb_id=123,
            german_title=movie_name,
            german_theatrical_release_date=release_date,
        )

    return build_kino_agent(
        scrape_listings=scraper,
        metadata_lookup=metadata_lookup,
        clock=fixed_clock,
        max_retries=max_retries,
        retry_backoff_s=0.0,
    )


def test_retries_once_then_filters_to_original_versions() -> None:
    scraper = RecordingScraper(
        [_listing("Astor", "OmU"), _listing("CineStar", None)],
        [
            _listing("Astor", "OmU"),
            _listing("Harmonie", "OV"),
            _listing("CineStar", "DE"),
        ],
    )
    agent = _agent(scraper, release_date=date(2030, 6, 1))

    schedule = agent.find_original_screenings("Example Movie", "Berlin")

    assert schedule.status == "ok"
    assert scraper.calls == 2
    assert [listing.cinema_name for listing in schedule.listings] == [
        "Astor",
        "Harmonie",
    ]
    assert all(
        listing.language_version in {"OV", "OmU"} for listing in schedule.listings
    )
    assert schedule.release_date == "2030-06-01"


def test_gives_up_after_max_retries() -> None:
    scraper = RecordingScraper([_listing("CineStar", None)])
    agent = _agent(scraper, max_retries=2)

    schedule = agent.find_original_screenings("Example Movie", "Berlin")

    assert schedule.status == "invalid_data"
    assert "CineStar" in schedule.message
    assert scraper.calls == 3


def test_scraper_http_error_is_retried() -> None:
    scraper = RecordingScraper(
        httpx.ConnectError("Connection failed"),
        [_listing("Astor", "OV")],
    )
    agent = _agent(scraper)

    schedule = agent.find_original_screenings("Example Movie", "Berlin")

    assert schedule.status == "ok"
    assert scraper.calls == 2
    assert [listing.cinema_name for listing in schedule.listings] == ["Astor"]


def test_zero_retries_fails_fast() -> None:
    scraper = RecordingScraper([_listing("CineStar", None)])
    agent = _agent(scraper, max_retries=0)

    schedule = agent.find_original_screenings("Example Movie", "Berlin")

    assert schedule.status == "invalid_data"
    assert scraper.calls == 1


def test_negative_max_retries_rejected() -> None:
    with pytest.raises(ValueError, match="max_retries"):
        _agent(RecordingScraper([]), max_retries=-1)


def test_recursion_limit_covers_worst_case() -> None:
    scraper = RecordingScraper([_listing("CineStar", None)])
    agent = _agent(scraper, max_retries=5)

    schedule = agent.find_original_screenings("Example Movie", "Berlin")

    assert schedule.status == "invalid_data"
    assert scraper.calls == 6


@pytest.mark.parametrize(
    ("release_date", "expected_status", "message_fragment"),
    [
        (date(2030, 7, 1), "upcoming", "01 Jul 2030"),
        (date(2030, 6, 1), "no_screenings", "01 Jun 2030"),
        (date(2030, 6, 15), "no_screenings", "15 Jun 2030"),
        (None, "no_screenings", "No future screenings"),
    ],
)
def test_empty_listings_classification(
    release_date: date | None,
    expected_status: ScheduleStatus,
    message_fragment: str,
) -> None:
    scraper = RecordingScraper([])
    agent = _agent(scraper, release_date=release_date)

    schedule = agent.find_original_screenings("Example Movie", "Berlin")

    assert schedule.status == expected_status
    assert message_fragment in schedule.message
    assert schedule.listings == []
    assert scraper.calls == 1


def test_future_dubbed_screenings_do_not_mean_upcoming() -> None:
    scraper = RecordingScraper([_listing("CineStar", "DE")])
    agent = _agent(scraper, release_date=date(2030, 6, 1))

    schedule = agent.find_original_screenings("Example Movie", "Berlin")

    assert schedule.status == "no_screenings"
    assert "no future original-version" in schedule.message
    assert schedule.listings == []


@pytest.mark.parametrize("time_str", ["11:00", "13:00"])
def test_screenings_today_use_time_not_just_date(time_str: str) -> None:
    scraper = RecordingScraper(
        [
            _listing(
                "Astor",
                "OV",
                date_str="2030-06-15",
                time_str=time_str,
            )
        ]
    )
    agent = _agent(scraper)

    schedule = agent.find_original_screenings("Example Movie", "Berlin")

    expected_status = "past" if time_str == "11:00" else "ok"
    assert schedule.status == expected_status


def test_preview_screenings_override_future_release_date() -> None:
    scraper = RecordingScraper([_listing("Astor", "OV")])
    agent = _agent(scraper, release_date=date(2030, 7, 1))

    schedule = agent.find_original_screenings("Example Movie", "Berlin")

    assert schedule.status == "ok"
    assert len(schedule.listings) == 1
    assert schedule.release_date == "2030-07-01"


def test_invalid_screening_date_returns_invalid_data() -> None:
    scraper = RecordingScraper([_listing("Astor", "OV", date_str="not-a-date")])
    agent = _agent(scraper)

    schedule = agent.find_original_screenings("Example Movie", "Berlin")

    assert schedule.status == "invalid_data"
    assert "invalid screening date or time" in schedule.message
    assert schedule.listings == []


def test_missing_metadata_does_not_hide_valid_screenings() -> None:
    def missing_metadata(movie_name: str) -> MovieMetadata | None:
        return None

    scraper = RecordingScraper([_listing("Astor", "OV")])
    agent = build_kino_agent(
        scrape_listings=scraper,
        metadata_lookup=missing_metadata,
        clock=fixed_clock,
    )

    schedule = agent.find_original_screenings("Example Movie", "Berlin")

    assert schedule.status == "ok"
    assert schedule.release_date is None
    assert len(schedule.listings) == 1


def test_metadata_failure_does_not_hide_valid_screenings() -> None:
    def failing_metadata(movie_name: str) -> MovieMetadata | None:
        raise httpx.ConnectError("Metadata service unavailable")

    scraper = RecordingScraper([_listing("Astor", "OV")])
    agent = build_kino_agent(
        scrape_listings=scraper,
        metadata_lookup=failing_metadata,
        clock=fixed_clock,
    )

    schedule = agent.find_original_screenings("Example Movie", "Berlin")

    assert schedule.status == "ok"
    assert schedule.release_date is None
    assert len(schedule.listings) == 1
    assert schedule.warnings


@pytest.mark.parametrize(
    ("failure", "expected_status"),
    [
        (MovieNotFoundError("Movie not found"), "title_not_found"),
        (AmbiguousMovieError("Choose an exact title"), "ambiguous_title"),
        (
            MetadataUnavailableError("TMDb unavailable"),
            "metadata_unavailable",
        ),
    ],
)
def test_title_and_metadata_failures_are_not_empty_results(
    failure: Exception,
    expected_status: ScheduleStatus,
) -> None:
    scraper = RecordingScraper(failure)
    agent = _agent(scraper)

    schedule = agent.find_original_screenings("Example Movie", "Berlin")

    assert schedule.status == expected_status
    assert schedule.message == str(failure)
    assert scraper.calls == 1


def test_total_cinema_failure_is_not_no_screenings() -> None:
    scraper = RecordingScraper(httpx.ConnectError("Cinema API unavailable"))
    agent = _agent(scraper, max_retries=2)

    schedule = agent.find_original_screenings("Example Movie", "Berlin")

    assert schedule.status == "search_failed"
    assert scraper.calls == 3
    assert schedule.listings == []


def test_partial_results_preserve_available_showtimes() -> None:
    scraper = RecordingScraper(
        ScrapeResult(
            listings=[_listing("Astor", "OV")],
            failed_cinemas=["CineStar"],
        )
    )
    agent = _agent(scraper)

    schedule = agent.find_original_screenings("Example Movie", "Berlin")

    assert schedule.status == "ok"
    assert [listing.cinema_name for listing in schedule.listings] == ["Astor"]
    assert schedule.failed_cinemas == ["CineStar"]


def test_incomplete_coverage_is_not_classified_as_past() -> None:
    scraper = RecordingScraper(
        ScrapeResult(
            listings=[],
            failed_cinemas=["CineStar"],
        )
    )
    agent = _agent(scraper, release_date=date(2030, 6, 1))

    schedule = agent.find_original_screenings("Example Movie", "Berlin")

    assert schedule.status == "no_screenings"
    assert schedule.failed_cinemas == ["CineStar"]
    assert "successfully checked" in schedule.message


@pytest.mark.parametrize(
    ("version", "expected_status"),
    [
        ("OV", "ok"),
        ("OmU", "ok"),
        ("OmEU", "ok"),
        ("DE", "no_screenings"),
        ("Unknown", "no_screenings"),
    ],
)
def test_agent_filters_language_versions(
    version: LanguageVersion,
    expected_status: ScheduleStatus,
) -> None:
    scraper = RecordingScraper([_listing("Astor", version)])
    agent = _agent(scraper)

    schedule = agent.find_original_screenings("Example Movie", "Berlin")

    assert schedule.status == expected_status
    assert scraper.calls == 1

    if expected_status == "ok":
        assert len(schedule.listings) == 1
        assert schedule.listings[0].language_version == version
    else:
        assert schedule.listings == []
