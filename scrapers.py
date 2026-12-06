"""Real listings scraper for kino.de. Inject into build_kino_agent(scrape_listings=...)."""

import logging
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from city_normalizer import CityNormalizer
from models import CinemaShowtime, LanguageVersion

logger = logging.getLogger(__name__)

# Order matters: "omu" must be checked before "ov" since "OmU" doesn't contain "ov",
# but a label like "OV mit Untertiteln" should still map to OmU if it's listed first.
_VERSION_MARKERS: tuple[tuple[str, LanguageVersion], ...] = (
    ("omu", "OmU"),
    ("omeu", "OmU"),  # original with English subtitles
    ("untertitel", "OmU"),
    ("ov", "OV"),
    ("original", "OV"),
)


def parse_language_version(label: str) -> LanguageVersion | None:
    """Map a site's free-text version label onto our Literal. None if unknown."""
    if not label:
        return "DE"  # treat missing/unknown as dubbed instead of None
    lowered = label.lower()
    for marker, version in _VERSION_MARKERS:
        if marker in lowered:
            return version
    return "DE"  # a label we don't recognise as original is treated as dubbed


class KinoDeClient:
    """Real kino.de API client using two endpoints.

    Endpoint 1: https://www.kino.de/api/cinema-program/entity
        Returns: { "cities": [...], "cinemas": [...] }

    Endpoint 2: https://kntkapi.apps.stroeermb.de/api/cinema/{spcId}/
        Returns: { "type": "cinema", "name": "...", "movies": [...], "showtimes": [...] }
    """

    OVERVIEW_BASE_URL = "https://www.kino.de"
    SHOWTIMES_BASE_URL = "https://kntkapi.apps.stroeermb.de"

    def __init__(self, city_name: str, timeout_s: float = 10.0) -> None:
        """Initialize client and load cinema data for the given city.

        Args:
            city_name: Name of the city (e.g., 'Frankfurt am Main'), case-insensitive
            timeout_s: Request timeout in seconds

        Raises:
            ValueError: If city not found in the overview
        """
        # Normalize city name
        normalizer = CityNormalizer(timeout_s)
        normalized_city = normalizer.normalize(city_name)

        self._city_name = normalized_city
        self._timeout_s = timeout_s
        self._client = httpx.Client(
            timeout=timeout_s,
            headers={"User-Agent": "kino-agent/0.1 (personal project)"},
        )

        # Fetch the overview and find cinemas for this city
        overview = self._fetch_overview()
        self._cinema_spc_ids = self._find_cinemas_for_city(overview, city_name)

        if not self._cinema_spc_ids:
            raise ValueError(f"City '{city_name}' not found or has no cinemas")

        logger.info("Loaded %d cinema(s) for %s", len(self._cinema_spc_ids), city_name)

        # Cache available German titles from all cinemas for fuzzy matching
        self._all_available_titles = self._extract_all_titles()

        # Store cinema URLs along with names
        self._cinema_urls = self._extract_cinema_urls(overview)

    def _extract_cinema_urls(self, overview: dict[str, Any]) -> dict[str, str]:
        """Extract cinema URLs. Returns dict mapping spc_id -> url."""
        cinema_urls = {}
        for cinema in overview.get("cinemas", []):
            spc_id = cinema.get("spcId")
            url = cinema.get("url")  # Check if API provides this
            if spc_id and url:
                cinema_urls[spc_id] = url

        return cinema_urls

    def _extract_all_titles(self) -> list[str]:
        """Get all movie titles currently showing in this city."""
        titles = set()
        for spc_id in self._cinema_spc_ids:
            cinema_data = self._fetch_cinema_showtimes(spc_id)
            for movie in cinema_data.get("movies", []):
                titles.add(movie.get("title"))
        return list(titles)

    def _fetch_overview(self) -> dict[str, Any]:
        """Fetch the city/cinema overview from endpoint 1."""
        response = self._client.get(
            f"{self.OVERVIEW_BASE_URL}/api/cinema-program/entity"
        )
        response.raise_for_status()
        return response.json()

    def _find_cinemas_for_city(
        self, overview: dict[str, Any], city_name: str
    ) -> dict[str, str]:
        """Find all cinemas for a given city.

        Returns a dict mapping spcId -> cinema_name.
        """
        wanted_city = city_name.casefold()

        # Find the city entry (case-insensitive match)
        city_entry = None
        for city in overview.get("cities", []):
            if city.get("name", "").casefold() == wanted_city:
                city_entry = city
                break

        if not city_entry:
            logger.warning("City '%s' not found in overview", city_name)
            return {}

        city_id = city_entry.get("spcId")
        logger.info("Found city '%s' with ID %s", city_name, city_id)

        # Collect all cinemas for this city
        cinemas_dict = {}
        for cinema in overview.get("cinemas", []):
            if (
                cinema.get("city") == city_name
                or cinema.get("city", "").casefold() == wanted_city
            ):
                spc_id = cinema.get("spcId")
                name = cinema.get("name")
                if spc_id and name:
                    cinemas_dict[spc_id] = name

        return cinemas_dict

    # --- ReleaseChecker: Callable[[str], bool] ---
    def is_released(self, movie_name: str) -> bool:
        """Check if movie is released by looking for it in current showtimes.

        Returns True if the movie appears in showtimes for any cinema, False otherwise.
        """
        from title_resolver import TitleResolver

        # Resolve the title first (English → German, handle typos)
        try:
            resolver = TitleResolver()
            movie_name, _ = resolver.resolve_title(
                movie_name, self._all_available_titles
            )
            logger.info("Resolved movie title to: %s", movie_name)
        except ValueError as exc:
            logger.warning("Could not resolve title: %s", exc)
            # Continue with original input if resolution fails

        wanted = movie_name.casefold()

        for _, spc_id in enumerate(self._cinema_spc_ids):
            try:
                cinema_data = self._fetch_cinema_showtimes(spc_id)
                movies = cinema_data.get("movies", [])

                for movie in movies:
                    if movie.get("title", "").casefold() == wanted:
                        logger.info("Movie '%s' found in cinema showtimes", movie_name)
                        return True
            except (ValueError, RuntimeError, httpx.HTTPError) as exc:
                logger.debug("Error checking showtimes for cinema %s: %s", spc_id, exc)
                continue

        logger.info("Movie '%s' not found in any cinema showtimes", movie_name)
        return False

    def _fetch_cinema_showtimes(self, spc_id: str) -> dict[str, Any]:
        """Fetch showtimes for a single cinema from endpoint 2."""
        response = self._client.get(f"{self.SHOWTIMES_BASE_URL}/api/cinema/{spc_id}/")
        response.raise_for_status()
        return response.json()

    # --- ListingsScraper: Callable[[str, str], list[CinemaShowtime]] ---
    def scrape_listings(self, movie_name: str, city: str) -> list[CinemaShowtime]:
        """Scrape showtimes for a movie across all cinemas in the city.

        Returns a list of CinemaShowtime objects, deduplicated by cinema/language combo.
        """
        from title_resolver import TitleResolver

        # Resolve the title (English → German, handle typos)
        try:
            resolver = TitleResolver()
            resolved_title, _ = resolver.resolve_title(
                movie_name, self._all_available_titles
            )
            logger.info("Resolved '%s' to '%s'", movie_name, resolved_title)
            movie_name = resolved_title
        except ValueError as exc:
            logger.warning("Could not resolve title '%s': %s", movie_name, exc)
            # Return empty list instead of continuing with unresolved title
            return []

        wanted = movie_name.casefold()
        # Now key includes spc_id for URL lookup
        listings: dict[
            tuple[str, str, LanguageVersion | None], dict[str, list[str]]
        ] = {}  # (spc_id, cinema, version) -> {date -> [times]}

        for spc_id, cinema_name in self._cinema_spc_ids.items():
            try:
                cinema_data = self._fetch_cinema_showtimes(spc_id)

                # Find the movie in this cinema's list
                movie_id = None
                for movie in cinema_data.get("movies", []):
                    if movie.get("title", "").casefold() == wanted:
                        movie_id = movie.get("id")
                        break

                if not movie_id:
                    continue

                # Collect showtimes for this movie in this cinema
                times_by_version: dict[
                    LanguageVersion | None, dict[str, list[str]]
                ] = {}  # version -> {date -> [times]}

                for showtime in cinema_data.get("showtimes", []):
                    if showtime.get("movie", {}).get("id") == movie_id:
                        # Parse ISO format and convert to German timezone
                        showtime_str = showtime.get("showtime", "")
                        date_part = ""
                        time_part = ""

                        if showtime_str:
                            try:
                                # Parse ISO datetime (e.g., "2026-11-18T12:15:00Z")
                                dt = datetime.fromisoformat(showtime_str)
                                # Convert to German timezone
                                german_tz = ZoneInfo("Europe/Berlin")
                                dt_german = dt.astimezone(german_tz)
                                date_part = dt_german.strftime("%Y-%m-%d")
                                time_part = dt_german.strftime("%H:%M")
                            except ValueError:
                                continue

                        # Parse language version from the version array
                        version_array = showtime.get("version", [])
                        language_version = None
                        if version_array:
                            for ver_label in version_array:
                                parsed = parse_language_version(ver_label)
                                if parsed is not None:
                                    language_version = parsed
                                    break
                        else:
                            # Empty version array -> use default (which is now "DE")
                            language_version = parse_language_version("")

                        # Group by language version
                        if time_part and date_part:
                            if language_version not in times_by_version:
                                times_by_version[language_version] = {}
                            if date_part not in times_by_version[language_version]:
                                times_by_version[language_version][date_part] = []
                            times_by_version[language_version][date_part].append(
                                time_part
                            )

                # Add to consolidated listings
                for language_version, dates_dict in times_by_version.items():
                    key = (spc_id, cinema_name, language_version)
                    if key not in listings:
                        listings[key] = {}
                    for date, times in dates_dict.items():
                        if date not in listings[key]:
                            listings[key][date] = []
                        listings[key][date].extend(times)

            except (ValueError, RuntimeError) as exc:
                logger.warning(
                    "Error fetching showtimes for cinema %s: %s", cinema_name, exc
                )
                continue

        # Convert to CinemaShowtime list with deduplicated times
        result = [
            CinemaShowtime(
                cinema_name=cinema_name,
                showtimes=sorted(
                    {t for times_list in dates_dict.values() for t in times_list}
                ),
                language_version=language_version,
                cinema_url=self._cinema_urls.get(spc_id),
                dates=sorted(dates_dict.keys()),
                showtimes_by_date={
                    date: sorted(set(times)) for date, times in dates_dict.items()
                },
            )
            for (spc_id, cinema_name, language_version), dates_dict in sorted(
                listings.items(), key=lambda x: (x[0][1], x[0][2] or "")
            )
        ]

        return result
