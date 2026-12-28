"""Synthetic data for the interactive demo. No external requests."""

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from errors import MetadataUnavailableError
from kino_agent import berlin_now, build_kino_agent
from models import (
    CinemaSchedule,
    CinemaShowtime,
    LanguageVersion,
    MovieCandidate,
    MovieMetadata,
    ScrapeResult,
)


@dataclass(frozen=True)
class _DemoFilm:
    title: str
    release_offset_days: int
    aliases: tuple[str, ...] = ()


# These identifiers are fictional, not actual TMDb movie identifiers.
_FILMS: dict[int, _DemoFilm] = {
    900001: _DemoFilm("The Last Lighthouse", -30),
    900002: _DemoFilm(
        "The Last Lighthouse: A New Dawn",
        -7,
        aliases=("lighthouse 2",),
    ),
    900003: _DemoFilm(
        "Orbit Three",
        14,
        aliases=("orbit 3",),
    ),
    900004: _DemoFilm("Winter Letters", -60),
    900005: _DemoFilm("Paper Moons", -90),
    900006: _DemoFilm("Yesterday's Lantern", -365),
}

_CITIES = ("Berlin", "Frankfurt am Main", "München")
# Day offsets are relative to today. All times are local Berlin time.
_SHOWTIMES: dict[str, dict[LanguageVersion, dict[int, tuple[str, ...]]]] = {
    "Berlin": {
        "OV": {
            1: ("15:30", "20:30"),
            2: ("18:00",),
        },
        "OmU": {
            1: ("17:45",),
            3: ("16:00", "20:15"),
        },
        "OmEU": {
            2: ("19:15",),
        },
        "DE": {
            1: ("14:00", "18:30"),
        },
    },
    "Frankfurt am Main": {
        "OV": {
            1: ("16:15", "19:45", "22:00"),
            3: ("20:00",),
        },
        "OmU": {
            2: ("17:30", "20:15"),
        },
        "OmEU": {
            1: ("18:45",),
            3: ("21:00",),
        },
        "DE": {
            2: ("15:00", "18:00"),
        },
    },
    "München": {
        "OV": {
            2: ("16:45", "20:00"),
        },
        "OmU": {
            1: ("18:15", "21:00"),
            2: ("19:30",),
        },
        "OmEU": {
            3: ("17:00", "20:45"),
        },
        "DE": {
            1: ("13:30", "17:00"),
        },
    },
}


class DemoBackend:
    def __init__(
        self,
        *,
        clock: Callable[[], datetime] = berlin_now,
    ) -> None:
        self._clock = clock

    @staticmethod
    def get_city_names() -> list[str]:
        return list(_CITIES)

    @staticmethod
    def _get_film(movie_id: int) -> _DemoFilm:
        film = _FILMS.get(movie_id)
        if film is None:
            raise MetadataUnavailableError("Unknown demo movie.")
        return film

    @staticmethod
    def _validate_movie_id(movie_id: int) -> None:
        if movie_id not in _FILMS:
            raise MetadataUnavailableError("Unknown demo movie.")

    def search_candidates(self, query: str) -> list[MovieCandidate]:
        words = re.findall(r"\w+", query.casefold())
        if not words:
            return []

        today = self._clock().date()
        candidates: list[MovieCandidate] = []

        for movie_id, film in _FILMS.items():
            searchable = " ".join((film.title, *film.aliases)).casefold()

            if not all(word in searchable for word in words):
                continue

            release_date = today + timedelta(days=film.release_offset_days)
            candidates.append(
                MovieCandidate(
                    tmdb_id=movie_id,
                    title=film.title,
                    original_title=film.title,
                    release_year=release_date.year,
                )
            )

        return candidates

    def lookup_metadata_by_id(self, movie_id: int) -> MovieMetadata:
        film = self._get_film(movie_id)

        return MovieMetadata(
            tmdb_id=movie_id,
            german_title=film.title,
            german_theatrical_release_date=(
                self._clock().date() + timedelta(days=film.release_offset_days)
            ),
        )

    def _scrape_result(
        self,
        movie_id: int,
        city: str,
        today: date,
    ) -> ScrapeResult:
        self._validate_movie_id(movie_id)

        if city not in _CITIES:
            raise ValueError(f"Unsupported demo city: {city}")

        # Upcoming film, without any published screenings.
        if movie_id == 900003:
            return ScrapeResult()

        # Demonstrates different availability across cities.
        if movie_id == 900004 and city != "Berlin":
            return ScrapeResult()

        listings: list[CinemaShowtime] = []

        for version, daily_times in _SHOWTIMES[city].items():
            if movie_id == 900006:
                dates = {
                    (today - timedelta(days=1)).isoformat(): ["18:00"],
                }
            else:
                dates = {
                    (today + timedelta(days=offset)).isoformat(): list(times)
                    for offset, times in daily_times.items()
                }

            listings.append(
                CinemaShowtime(
                    cinema_id=f"demo-{city}-1",
                    cinema_name="Demo Lichtspielhaus",
                    language_version=version,
                    cinema_url=None,
                    showtimes_by_date=dates,
                )
            )

        return ScrapeResult(
            listings=listings,
            failed_cinemas=(["Demo Studiokino"] if movie_id == 900005 else []),
        )

    def search_movie_in_city(
        self,
        city: str,
        selected_movie: MovieMetadata,
    ) -> CinemaSchedule:
        self._validate_movie_id(selected_movie.tmdb_id)

        now = self._clock()

        def scrape_selected(
            _movie_name: str,
            search_city: str,
        ) -> ScrapeResult:
            return self._scrape_result(
                selected_movie.tmdb_id,
                search_city,
                now.date(),
            )

        def selected_metadata(
            _movie_name: str,
        ) -> MovieMetadata:
            return selected_movie

        def fixed_clock() -> datetime:
            return now

        agent = build_kino_agent(
            scrape_listings=scrape_selected,
            metadata_lookup=selected_metadata,
            clock=fixed_clock,
            max_retries=0,
        )
        return agent.find_original_screenings(
            selected_movie.german_title,
            city,
        )
