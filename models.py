from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, computed_field

# A Literal instead of a free-form str means an invalid tag such as "English"
# is rejected by Pydantic at construction time rather than slipping through.
LanguageVersion = Literal["OV", "OmU", "OmEU", "DE", "Unknown"]


# OV: original audio, no subtitles indicated.
# OmU: original audio with subtitles; language not specified.
# OmEU: original audio with English subtitles.
# DE and Unknown are excluded from original-version results.
ORIGINAL_VERSIONS: frozenset[LanguageVersion] = frozenset({"OV", "OmU", "OmEU"})


# Explicit status instead of overloading an error string: routers branch on
# this, and callers can switch on it without parsing messages.
ScheduleStatus = Literal[
    "ok",
    "unreleased",
    "upcoming",
    "past",
    "no_screenings",
    "invalid_data",
    "title_not_found",
    "ambiguous_title",
    "metadata_unavailable",
    "search_failed",
]


class MovieCandidate(BaseModel):
    tmdb_id: int
    title: str
    original_title: str = ""
    release_year: int | None = None


class MovieMetadata(BaseModel):
    tmdb_id: int
    german_title: str
    german_theatrical_release_date: date | None = None


class CinemaShowtime(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cinema_id: str | None = Field(
        default=None,
        description="Cinema identifier supplied by kino.de.",
    )

    cinema_name: str = Field(
        description="Name of the theater, e.g., CineStar Metropolis"
    )
    language_version: LanguageVersion | None = Field(
        default=None,
        description=(
            "OV, OmU, OmEU, DE, or Unknown. None indicates missing classification data."
        ),
    )
    cinema_url: str | None = None
    showtimes_by_date: dict[str, list[str]] = Field(
        default_factory=dict,
        description="Screening dates mapped to local Europe/Berlin times.",
    )

    @computed_field
    @property
    def dates(self) -> list[str]:
        return sorted(self.showtimes_by_date)

    @computed_field
    @property
    def showtimes(self) -> list[str]:
        return sorted(
            {time for times in self.showtimes_by_date.values() for time in times}
        )


class ScrapeResult(BaseModel):
    listings: list[CinemaShowtime] = Field(default_factory=list)
    failed_cinemas: list[str] = Field(default_factory=list)


class CinemaSchedule(BaseModel):
    movie_name: str
    city: str
    listings: list[CinemaShowtime] = Field(default_factory=list)
    status: ScheduleStatus = "ok"
    # Human-readable detail for non-"ok" statuses.
    message: str = ""
    release_date: str | None = Field(
        default=None,
        description="Earliest known German theatrical release date (YYYY-MM-DD).",
    )
    warnings: list[str] = Field(default_factory=list)
    failed_cinemas: list[str] = Field(default_factory=list)
