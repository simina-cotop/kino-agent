import logging
import os
from datetime import date, datetime

import httpx
from dotenv import load_dotenv
from pydantic import BaseModel, Field

from errors import (
    AmbiguousMovieError,
    MetadataUnavailableError,
    MovieNotFoundError,
)
from models import MovieCandidate, MovieMetadata

load_dotenv()
logger = logging.getLogger(__name__)


class _SearchMovie(BaseModel):
    id: int
    title: str
    original_title: str = ""
    release_date: str = ""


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

    def search_candidates(self, user_input: str) -> list[MovieCandidate]:
        """Return suggestions for user selection, without choosing a movie."""
        query = user_input.strip()
        if not query:
            return []

        if not self.tmdb_api_key:
            raise MetadataUnavailableError(
                "TMDb is not configured. Check TMDB_API_KEY."
            )

        try:
            with httpx.Client(
                base_url=self.tmdb_base_url,
                params={"api_key": self.tmdb_api_key},
                headers={"accept": "application/json"},
                timeout=10.0,
                transport=self._transport,
            ) as client:
                response = client.get(
                    "/search/movie",
                    params={
                        "query": query,
                        "language": "de-DE",
                        "include_adult": "false",
                    },
                )
                response.raise_for_status()
                search = _SearchResponse.model_validate(response.json())

            candidates: dict[int, MovieCandidate] = {}

            for movie in search.results:
                release_year = (
                    date.fromisoformat(movie.release_date).year
                    if movie.release_date
                    else None
                )

                candidates.setdefault(
                    movie.id,
                    MovieCandidate(
                        tmdb_id=movie.id,
                        title=movie.title,
                        original_title=movie.original_title,
                        release_year=release_year,
                    ),
                )

            return list(candidates.values())

        except (httpx.HTTPError, ValueError) as exc:
            raise MetadataUnavailableError(
                "Movie suggestions could not be retrieved. Please try again later."
            ) from exc

    def resolve_title(
        self,
        user_input: str,
        available_titles: list[str],
        *,
        selected_movie: MovieMetadata | None = None,
    ) -> tuple[str, str | None]:
        """Match cinema titles without replacing an explicitly selected movie."""
        if selected_movie is None:
            cinema_title = self._match_catalog_title(user_input, available_titles)
            if cinema_title is not None:
                return cinema_title, None

            metadata = self.lookup_metadata(user_input)
            if metadata is None:
                raise MovieNotFoundError(
                    f"No movie was identified for '{user_input}'. "
                    "Try its exact German, English, or original title."
                )
        else:
            metadata = selected_movie

        cinema_title = self._match_catalog_title(
            metadata.german_title, available_titles
        )
        release_date = metadata.german_theatrical_release_date

        return (
            cinema_title or metadata.german_title,
            release_date.isoformat() if release_date is not None else None,
        )

    def _match_catalog_title(self, title: str, candidates: list[str]) -> str | None:
        """Match formatting differences, but reject ambiguous catalog titles."""
        wanted = self._normalize_title(title)
        if not wanted:
            return None

        matches = [
            candidate
            for candidate in candidates
            if self._normalize_title(candidate) == wanted
        ]

        if len(matches) > 1:
            raise AmbiguousMovieError(
                f"Multiple cinema titles match '{title}'. The movie could not be selected safely."
            )

        return matches[0] if matches else None

    @staticmethod
    def _normalize_title(title: str) -> str:
        return "".join(
            character for character in title.casefold() if character.isalnum()
        )

    @staticmethod
    def _metadata_from_responses(
        movie: _SearchMovie,
        releases: _ReleaseResponse,
    ) -> MovieMetadata:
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

            used_english_search = False

            if not matches:
                response = client.get(
                    "/search/movie",
                    params={"query": user_input, "language": "en-US"},
                )
                response.raise_for_status()
                english_search = _SearchResponse.model_validate(response.json())

                if not search.results and not english_search.results:
                    return None

                matches = [
                    movie
                    for movie in english_search.results
                    if wanted
                    in {
                        self._normalize_title(movie.title),
                        self._normalize_title(movie.original_title),
                    }
                ]
                used_english_search = True

            if len(matches) != 1:
                raise AmbiguousMovieError(
                    f"Could not identify '{user_input}' uniquely. "
                    "Try its exact German, English, or original title. "
                    "Movies with identical titles need a year or movie selection."
                )

            movie = matches[0]

            if used_english_search:
                response = client.get(
                    f"/movie/{movie.id}",
                    params={"language": "de-DE"},
                )
                response.raise_for_status()
                german_movie = _SearchMovie.model_validate(response.json())

                if german_movie.id != movie.id:
                    raise MetadataUnavailableError(
                        "TMDb returned inconsistent movie metadata."
                    )

                movie = german_movie

            response = client.get(f"/movie/{movie.id}/release_dates")
            response.raise_for_status()
            releases = _ReleaseResponse.model_validate(response.json())

        return self._metadata_from_responses(movie, releases)

    def lookup_metadata_by_id(self, tmdb_id: int) -> MovieMetadata:
        """Load the explicitly selected movie without another title search."""
        if not self.tmdb_api_key:
            raise MetadataUnavailableError(
                "TMDb is not configured. Check TMDB_API_KEY."
            )

        try:
            with httpx.Client(
                base_url=self.tmdb_base_url,
                params={"api_key": self.tmdb_api_key},
                headers={"accept": "application/json"},
                timeout=10.0,
                transport=self._transport,
            ) as client:
                response = client.get(
                    f"/movie/{tmdb_id}",
                    params={"language": "de-DE"},
                )
                response.raise_for_status()
                movie = _SearchMovie.model_validate(response.json())

                if movie.id != tmdb_id:
                    raise MetadataUnavailableError(
                        "TMDb returned inconsistent movie metadata."
                    )

                response = client.get(f"/movie/{tmdb_id}/release_dates")
                response.raise_for_status()
                releases = _ReleaseResponse.model_validate(response.json())

            return self._metadata_from_responses(movie, releases)

        except (httpx.HTTPError, ValueError) as exc:
            raise MetadataUnavailableError(
                "TMDb metadata could not be retrieved. Please try again later."
            ) from exc

    def lookup_metadata(self, user_input: str) -> MovieMetadata | None:
        try:
            return self._lookup_metadata(user_input)
        except AmbiguousMovieError:
            raise
        except (httpx.HTTPError, ValueError) as exc:
            raise MetadataUnavailableError(
                "TMDb metadata could not be retrieved. Please try again later."
            ) from exc
