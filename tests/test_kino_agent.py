import pytest

from kino_agent import CinemaShowtime, build_kino_agent
from models import LanguageVersion


def _listing(name: str, version: LanguageVersion | None) -> CinemaShowtime:
    return CinemaShowtime(
        cinema_name=name, showtimes=["20:00"], language_version=version
    )


class RecordingScraper:
    """Returns the given per-call results in order (last one repeats) and counts calls.

    A result may be an Exception instance, which is raised instead of returned.
    """

    def __init__(self, *results: list[CinemaShowtime] | Exception) -> None:
        self._results = list(results)
        self.calls = 0

    def __call__(self, movie_name: str, city: str) -> list[CinemaShowtime]:
        result = self._results[min(self.calls, len(self._results) - 1)]
        self.calls += 1
        if isinstance(result, Exception):
            raise result
        return result


def always_released(_: str) -> bool:
    return True


def never_released(_: str) -> bool:
    return False


def test_retries_once_then_filters_to_original_versions() -> None:
    scraper = RecordingScraper(
        [_listing("Astor", "OmU"), _listing("CineStar", None)],
        [
            _listing("Astor", "OmU"),
            _listing("Harmonie", "OV"),
            _listing("CineStar", "DE"),
        ],
    )
    agent = build_kino_agent(
        is_released=always_released, scrape_listings=scraper, max_retries=2
    )

    schedule = agent.find_original_screenings("Dune", "Berlin")

    assert schedule.status == "ok"
    assert scraper.calls == 2
    assert [l.cinema_name for l in schedule.listings] == ["Astor", "Harmonie"]
    assert all(l.language_version in {"OV", "OmU"} for l in schedule.listings)


def test_gives_up_after_max_retries() -> None:
    scraper = RecordingScraper([_listing("CineStar", None)])
    agent = build_kino_agent(
        is_released=always_released, scrape_listings=scraper, max_retries=2
    )

    schedule = agent.find_original_screenings("Dune", "Berlin")

    assert schedule.status == "invalid_data"
    assert "CineStar" in schedule.message
    assert scraper.calls == 3  # initial attempt + 2 retries


def test_unreleased_movie_skips_scraping() -> None:
    scraper = RecordingScraper([])
    agent = build_kino_agent(is_released=never_released, scrape_listings=scraper)

    schedule = agent.find_original_screenings("Avatar 3", "Berlin")

    assert schedule.status == "unreleased"
    assert scraper.calls == 0


def test_only_dubbed_screenings_yields_empty_ok_schedule() -> None:
    scraper = RecordingScraper([_listing("CineStar", "DE")])
    agent = build_kino_agent(is_released=always_released, scrape_listings=scraper)

    schedule = agent.find_original_screenings("Dune", "Berlin")

    assert schedule.status == "ok"
    assert schedule.listings == []


def test_scraper_exception_is_retried() -> None:
    scraper = RecordingScraper(ConnectionError("timeout"), [_listing("Astor", "OV")])
    agent = build_kino_agent(is_released=always_released, scrape_listings=scraper)

    schedule = agent.find_original_screenings("Dune", "Berlin")

    assert schedule.status == "ok"
    assert scraper.calls == 2
    assert [l.cinema_name for l in schedule.listings] == ["Astor"]


def test_zero_retries_fails_fast() -> None:
    scraper = RecordingScraper([_listing("CineStar", None)])
    agent = build_kino_agent(
        is_released=always_released, scrape_listings=scraper, max_retries=0
    )

    schedule = agent.find_original_screenings("Dune", "Berlin")

    assert schedule.status == "invalid_data"
    assert scraper.calls == 1


def test_negative_max_retries_rejected() -> None:
    with pytest.raises(ValueError):
        build_kino_agent(
            is_released=always_released,
            scrape_listings=RecordingScraper([]),
            max_retries=-1,
        )


def test_recursion_limit_covers_worst_case() -> None:
    # Exhausting a larger retry budget must terminate cleanly, not raise GraphRecursionError.
    scraper = RecordingScraper([_listing("CineStar", None)])
    agent = build_kino_agent(
        is_released=always_released, scrape_listings=scraper, max_retries=5
    )

    schedule = agent.find_original_screenings("Dune", "Berlin")

    assert schedule.status == "invalid_data"
    assert scraper.calls == 6
