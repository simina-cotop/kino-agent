import logging
import os
from datetime import datetime
from difflib import get_close_matches

import httpx
from dotenv import load_dotenv
from pydantic import BaseModel, Field

from errors import (
    AmbiguousMovieError,
    MetadataUnavailableError,
    MovieNotFoundError,
)
from models import MovieMetadata

load_dotenv()
logger = logging.getLogger(__name__)


class _SearchMovie(BaseModel):
    id: int
    title: str
    original_title: str = ""


class _SearchResponse(BaseModel):
    results: list[_SearchMovie] = Field(default_factory=list)


class _ReleaseEntry(BaseModel):
    type: int
    release_date: datetime


class _CountryReleases(BaseModel):
    iso_3166_1: str
    release_dates: list[_ReleaseEntry] = Field(default_factory=list)


class _ReleaseResponse(BaseModel):
    results: list[_CountryReleases] = Field(default_factory=list)


class TitleResolver:
    def __init__(
        self,
        *,
        api_key: str | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.tmdb_api_key: str = api_key or os.getenv("TMDB_API_KEY", "")

        self.tmdb_base_url: str = "https://api.themoviedb.org/3"
        self._transport: httpx.BaseTransport | None = transport

    def resolve_title(
        self, user_input: str, available_titles: list[str]
    ) -> tuple[str, str | None]:
        """Resolve a cinema title, retaining identified movies without listings."""
        german_title = self._fuzzy_match(user_input, available_titles)
        if german_title:
            return german_title, None

        metadata = self.lookup_metadata(user_input)
        if metadata is None:
            raise MovieNotFoundError(
                f"No movie was identified for '{user_input}'. "
                "Try its exact German or original title."
            )

        cinema_title = self._fuzzy_match(metadata.german_title, available_titles)

        release_date = metadata.german_theatrical_release_date

        return (
            cinema_title or metadata.german_title,
            release_date.isoformat() if release_date is not None else None,
        )

    def _fuzzy_match(self, user_input: str, candidates: list[str]) -> str | None:
        """Find best fuzzy match in candidates.

        Args:
            user_input: User's typed title (can have typos)
            candidates: List of titles to match against

        Returns:
            Best match if found, None otherwise
        """

        matches = get_close_matches(user_input, candidates, n=1, cutoff=0.6)
        return matches[0] if matches else None

    @staticmethod
    def _normalize_title(title: str) -> str:
        return "".join(
            character for character in title.casefold() if character.isalnum()
        )

    def _lookup_metadata(self, user_input: str) -> MovieMetadata | None:
        """Find a movie and its earliest German theatrical release date."""
        if not self.tmdb_api_key:
            raise MetadataUnavailableError(
                "TMDb is not configured. Check TMDB_API_KEY."
            )
        with httpx.Client(
            base_url=self.tmdb_base_url,
            params={"api_key": self.tmdb_api_key},
            headers={"accept": "application/json"},
            timeout=10.0,
            transport=self._transport,
        ) as client:
            response = client.get(
                "/search/movie",
                params={"query": user_input, "language": "de-DE"},
            )
            response.raise_for_status()
            search = _SearchResponse.model_validate(response.json())

            if not search.results:
                return None

            wanted = self._normalize_title(user_input)
            matches = [
                movie
                for movie in search.results
                if wanted
                in {
                    self._normalize_title(movie.title),
                    self._normalize_title(movie.original_title),
                }
            ]

            if len(matches) != 1:
                raise AmbiguousMovieError(
                    f"Could not identify '{user_input}' uniquely. "
                    "Try its exact German or original title. "
                    "Movies with identical titles need a year or movie selection."
                )

            movie = matches[0]

            response = client.get(f"/movie/{movie.id}/release_dates")
            response.raise_for_status()
            releases = _ReleaseResponse.model_validate(response.json())

        theatrical_dates = [
            entry.release_date.date()
            for country in releases.results
            if country.iso_3166_1 == "DE"
            for entry in country.release_dates
            if entry.type in {2, 3}
        ]

        return MovieMetadata(
            tmdb_id=movie.id,
            german_title=movie.title,
            german_theatrical_release_date=min(theatrical_dates, default=None),
        )

    def lookup_metadata(self, user_input: str) -> MovieMetadata | None:
        try:
            return self._lookup_metadata(user_input)
        except AmbiguousMovieError:
            raise
        except (httpx.HTTPError, ValueError) as exc:
            raise MetadataUnavailableError(
                "TMDb metadata could not be retrieved. Please try again later."
            ) from exc
