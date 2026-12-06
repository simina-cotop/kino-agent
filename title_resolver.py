import logging
import os

from dotenv import load_dotenv

load_dotenv()
logger = logging.getLogger(__name__)


class TitleResolver:
    def __init__(self):
        self.tmdb_api_key = os.getenv("TMDB_API_KEY")
        if not self.tmdb_api_key:
            raise ValueError("TMDB_API_KEY environment variable not set")
        self.tmdb_base_url = "https://api.themoviedb.org/3"

    def resolve_title(
        self, user_input: str, available_titles: list[str]
    ) -> tuple[str, str | None]:
        """Resolve user input to a title available in kino.de.

        Returns: Tuple of (German title, release_date)
        Raises: ValueError if not found
        """
        # Step 1: Try fuzzy match directly
        german_title = self._fuzzy_match(user_input, available_titles)
        if german_title:
            return german_title, None

        # Step 2: Try TMDb lookup
        tmdb_german_title, release_date = self._lookup_tmdb(user_input)
        if not tmdb_german_title:
            raise ValueError(f"'{user_input}' not found on TMDb")

        # Step 3: Fuzzy match the TMDb German title
        german_title = self._fuzzy_match(tmdb_german_title, available_titles)
        if german_title:
            return german_title, release_date

        # Still no match - but return the release date anyway so agent can classify as past/upcoming
        raise ValueError(
            f"'{tmdb_german_title}' not in German cinemas (released {release_date})"
        )

    def _fuzzy_match(self, user_input: str, candidates: list[str]) -> str | None:
        """Find best fuzzy match in candidates.

        Args:
            user_input: User's typed title (can have typos)
            candidates: List of titles to match against

        Returns:
            Best match if found, None otherwise
        """
        from difflib import get_close_matches

        matches = get_close_matches(user_input, candidates, n=1, cutoff=0.6)
        return matches[0] if matches else None

    def _lookup_tmdb(self, english_title: str) -> tuple[str | None, str | None]:
        """Query TMDb for the movie and return (German title, release date).

        Returns:
            Tuple of (German title, release_date) if found, (None, None) otherwise
        """
        import httpx

        params = {
            "query": english_title,
            "language": "de",
            "api_key": self.tmdb_api_key,
        }
        url = f"{self.tmdb_base_url}/search/movie"

        headers = {
            "accept": "application/json",
        }

        try:
            response = httpx.get(url, headers=headers, params=params, timeout=10)
            response.raise_for_status()
            data = response.json()

            # Get first result
            results = data.get("results", [])
            if results:
                german_title = results[0].get("title")
                release_date = results[0].get("release_date")  # Format: "YYYY-MM-DD"
                logger.info(
                    "TMDb found '%s' as '%s' (released %s)",
                    english_title,
                    german_title,
                    release_date,
                )
                return german_title, release_date

            logger.info("TMDb: no results for '%s'", english_title)
            return None, None

        except httpx.HTTPError as exc:
            logger.warning("TMDb lookup failed for '%s': %s", english_title, exc)
            return None, None
