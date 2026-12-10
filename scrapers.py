"""Real listings scraper for kino.de. Inject into build_kino_agent(scrape_listings=...)."""

import logging
import re
from collections.abc import Sequence
from contextlib import ExitStack
from types import TracebackType
from typing import Self
from zoneinfo import ZoneInfo

import httpx
from pydantic import AwareDatetime, BaseModel, Field

from city_normalizer import CityNormalizer
from errors import CinemaSearchError
from models import CinemaShowtime, LanguageVersion, MovieMetadata, ScrapeResult

logger = logging.getLogger(__name__)


def parse_language_version(labels: Sequence[str]) -> LanguageVersion:
    """Classify all version labels together, independently of their order."""
    normalized = re.sub(
        r"[^\w]+",
        " ",
        " ".join(labels).casefold(),
    )
    tokens = set(normalized.split())

    original_markers = {
        "ov",
        "original",
        "originalversion",
        "originalfassung",
        "omu",
        "omeu",
        "omdu",
        "omdtu",
    }
    subtitle_markers = {
        "omu",
        "omeu",
        "omdu",
        "omdtu",
        "untertitel",
        "untertiteln",
        "subtitle",
        "subtitles",
        "ut",
    }

    has_original_audio = bool(tokens & original_markers)
    has_subtitles = bool(tokens & subtitle_markers)

    has_english_subtitles = "omeu" in tokens or bool(
        re.search(
            r"\b(?:englisch(?:e[nr]?)?|english|engl|en)\s+"
            r"(?:untertitel[n]?|subtitles?|ut)\b",
            normalized,
        )
    )

    has_german_audio = bool(
        tokens & {"de", "deutsch", "df", "synchronfassung", "synchronisiert"}
    ) or bool(re.search(r"\bdeutsche\s+fassung\b", normalized))

    if has_original_audio and has_german_audio:
        return "Unknown"

    if has_original_audio:
        if has_english_subtitles:
            return "OmEU"
        if has_subtitles:
            return "OmU"
        return "OV"

    if has_german_audio:
        return "DE"

    return "Unknown"


class _OverviewCity(BaseModel):
    name: str = Field(min_length=1)
    spcId: str | int | None = None


class _OverviewCinema(BaseModel):
    spcId: str | int
    name: str = Field(min_length=1)
    city: str = Field(min_length=1)
    url: str | None = None


class _OverviewResponse(BaseModel):
    cities: list[_OverviewCity]
    cinemas: list[_OverviewCinema]


class _CinemaMovie(BaseModel):
    id: str | int
    title: str = Field(min_length=1)


class _MovieReference(BaseModel):
    id: str | int


class _CinemaShowtime(BaseModel):
    movie: _MovieReference
    showtime: AwareDatetime
    version: list[str] | None = None


class _CinemaResponse(BaseModel):
    movies: list[_CinemaMovie]
    showtimes: list[_CinemaShowtime]


class KinoDeClient:
    """Real kino.de API client using two endpoints.

    Endpoint 1: https://www.kino.de/api/cinema-program/entity
        Returns: { "cities": [...], "cinemas": [...] }

    Endpoint 2: https://kntkapi.apps.stroeermb.de/api/cinema/{spcId}/
        Returns: { "type": "cinema", "name": "...", "movies": [...], "showtimes": [...] }
    """

    OVERVIEW_BASE_URL = "https://www.kino.de"
    SHOWTIMES_BASE_URL = "https://kntkapi.apps.stroeermb.de"

    def __init__(
        self,
        city_name: str,
        timeout_s: float = 10.0,
        *,
        http_client: httpx.Client | None = None,
    ) -> None:
        self._client: httpx.Client = (
            http_client
            if http_client is not None
            else httpx.Client(
                timeout=timeout_s,
                headers={"User-Agent": "kino-agent/0.1 (personal project)"},
            )
        )

        with ExitStack() as resources:
            if http_client is None:
                resources.callback(self._client.close)

            overview = self._fetch_overview()

            with CityNormalizer(
                http_client=self._client,
                city_names=[city.name for city in overview.cities],
            ) as normalizer:
                self._city_name: str = normalizer.normalize(city_name)

            self._cinema_spc_ids: dict[str, str] = self._find_cinemas_for_city(
                overview, self._city_name
            )

            if not self._cinema_spc_ids:
                raise ValueError(f"City '{self._city_name}' has no available cinemas")

            self._cinema_urls: dict[str, str] = self._extract_cinema_urls(overview)
            self._resources: ExitStack = resources.pop_all()

    def close(self) -> None:
        self._resources.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        _exc_type: type[BaseException] | None,
        _exc: BaseException | None,
        _traceback: TracebackType | None,
    ) -> None:
        self.close()

    def _extract_cinema_urls(self, overview: _OverviewResponse) -> dict[str, str]:
        """Map cinema identifiers to their available URLs."""
        return {
            str(cinema.spcId): cinema.url
            for cinema in overview.cinemas
            if cinema.spcId and cinema.url
        }

    def _fetch_overview(self) -> _OverviewResponse:
        response = self._client.get(
            f"{self.OVERVIEW_BASE_URL}/api/cinema-program/entity"
        )
        response.raise_for_status()
        return _OverviewResponse.model_validate_json(response.content)

    def _find_cinemas_for_city(
        self, overview: _OverviewResponse, city_name: str
    ) -> dict[str, str]:
        """Map cinema identifiers to names for the requested city."""
        wanted_city = city_name.casefold()

        city_entry = next(
            (city for city in overview.cities if city.name.casefold() == wanted_city),
            None,
        )

        if city_entry is None:
            logger.warning("City '%s' not found in overview", city_name)
            return {}

        logger.info(
            "Found city '%s' with ID %s",
            city_name,
            city_entry.spcId,
        )

        return {
            str(cinema.spcId): cinema.name
            for cinema in overview.cinemas
            if cinema.city.casefold() == wanted_city and cinema.spcId and cinema.name
        }

    def _fetch_cinema_showtimes(self, spc_id: str) -> _CinemaResponse:
        response = self._client.get(f"{self.SHOWTIMES_BASE_URL}/api/cinema/{spc_id}/")
        response.raise_for_status()
        return _CinemaResponse.model_validate_json(response.content)

    # --- ListingsScraper implementation ---
    def scrape_listings(
        self,
        movie_name: str,
        city: str,
        *,
        selected_movie: MovieMetadata | None = None,
    ) -> ScrapeResult:
        """Search cinema snapshots and report incomplete coverage."""
        from title_resolver import TitleResolver

        cinema_snapshots: dict[str, _CinemaResponse] = {}
        failed_cinemas: set[str] = set()

        for spc_id, cinema_name in self._cinema_spc_ids.items():
            try:
                cinema_snapshots[spc_id] = self._fetch_cinema_showtimes(spc_id)

            except (httpx.HTTPError, ValueError, CinemaSearchError) as exc:
                failed_cinemas.add(cinema_name)
                logger.warning(
                    "Could not load cinema '%s' (%s)",
                    cinema_name,
                    type(exc).__name__,
                )

        if not cinema_snapshots:
            raise CinemaSearchError(
                "No cinema data could be loaded. Please try again later."
            )

        available_titles = {
            movie.title for data in cinema_snapshots.values() for movie in data.movies
        }

        resolver = TitleResolver()
        resolved_title, _ = resolver.resolve_title(
            movie_name,
            sorted(available_titles),
            selected_movie=selected_movie,
        )
        wanted = resolved_title.casefold()

        # Now key includes spc_id for URL lookup
        listings: dict[
            tuple[str, str, LanguageVersion | None], dict[str, list[str]]
        ] = {}  # (spc_id, cinema, version) -> {date -> [times]}

        for spc_id, cinema_name in self._cinema_spc_ids.items():
            if spc_id not in cinema_snapshots:
                continue

            try:
                cinema_data = cinema_snapshots[spc_id]

                # Find the movie in this cinema's list
                movie_id = next(
                    (
                        movie.id
                        for movie in cinema_data.movies
                        if movie.title.casefold() == wanted
                    ),
                    None,
                )

                if movie_id is None:
                    continue

                # Collect showtimes for this movie in this cinema
                times_by_version: dict[
                    LanguageVersion | None, dict[str, list[str]]
                ] = {}  # version -> {date -> [times]}

                german_tz = ZoneInfo("Europe/Berlin")

                for showtime in cinema_data.showtimes:
                    if showtime.movie.id != movie_id:
                        continue

                    local_time = showtime.showtime.astimezone(german_tz)
                    date_part = local_time.strftime("%Y-%m-%d")
                    time_part = local_time.strftime("%H:%M")

                    language_version = parse_language_version(showtime.version or [])

                    dates_for_version = times_by_version.setdefault(
                        language_version, {}
                    )
                    dates_for_version.setdefault(date_part, []).append(time_part)

                # Add to consolidated listings
                for language_version, dates_dict in times_by_version.items():
                    key = (spc_id, cinema_name, language_version)
                    if key not in listings:
                        listings[key] = {}
                    for date, times in dates_dict.items():
                        if date not in listings[key]:
                            listings[key][date] = []
                        listings[key][date].extend(times)

            except (ValueError, CinemaSearchError) as exc:
                failed_cinemas.add(cinema_name)
                logger.warning(
                    "Could not process cinema '%s' (%s)",
                    cinema_name,
                    type(exc).__name__,
                )
                continue

        # Convert to CinemaShowtime list with deduplicated times
        result = [
            CinemaShowtime(
                cinema_id=spc_id,
                cinema_name=cinema_name,
                language_version=language_version,
                cinema_url=self._cinema_urls.get(spc_id),
                showtimes_by_date={
                    date: sorted(set(times)) for date, times in dates_dict.items()
                },
            )
            for (spc_id, cinema_name, language_version), dates_dict in sorted(
                listings.items(),
                key=lambda item: (item[0][1], item[0][2] or ""),
            )
        ]

        if len(failed_cinemas) == len(self._cinema_spc_ids):
            raise CinemaSearchError(
                "No cinema data could be processed. Please try again later."
            )

        return ScrapeResult(
            listings=result,
            failed_cinemas=sorted(failed_cinemas),
        )
