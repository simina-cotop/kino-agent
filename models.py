from typing import Literal

from pydantic import BaseModel, Field

# ==========================================
# DATA SCHEMAS (Pydantic)
# ==========================================

# A Literal instead of a free-form str means an invalid tag such as "English"
# is rejected by Pydantic at construction time rather than slipping through.
LanguageVersion = Literal["OV", "OmU", "DE"]


# OV  = original version, no subtitles
# OmU = original version with German subtitles
# These are the only versions we surface to the user; DE (dubbed) is dropped.
ORIGINAL_VERSIONS: frozenset[LanguageVersion] = frozenset({"OV", "OmU"})


# Explicit status instead of overloading an error string: routers branch on
# this, and callers can switch on it without parsing messages.
ScheduleStatus = Literal["ok", "unreleased", "upcoming", "past", "invalid_data"]


class CinemaShowtime(BaseModel):
    cinema_name: str = Field(
        description="Name of the theater, e.g., CineStar Metropolis"
    )
    showtimes: list[str] = Field(description="List of times, e.g., ['17:30', '20:15']")
    # None models a scraper that failed to pick up the tag. Validation catches
    # it and triggers a retry, so downstream nodes can rely on a real value.
    language_version: LanguageVersion | None = Field(
        default=None,
        description="OV, OmU, or DE. None if the scraper could not determine it.",
    )
    cinema_url: str | None = Field(
        default=None,
        description="URL to the cinema's kino.de page",
    )
    dates: list[str] = Field(
        default_factory=list,
        description="List of dates when showtimes are available, e.g., ['2026-11-21', '2026-11-22']",
    )
    showtimes_by_date: dict[str, list[str]] = Field(
        default_factory=dict,
        description="Map of date -> list of times, e.g., {'2026-11-21': ['17:00', '19:30']}",
    )


class CinemaSchedule(BaseModel):
    movie_name: str
    city: str
    listings: list[CinemaShowtime] = Field(default_factory=list)
    status: ScheduleStatus = "ok"
    # Human-readable detail for non-"ok" statuses.
    message: str = ""
    release_date: str | None = Field(
        default=None,
        description="Movie release date from TMDb (YYYY-MM-DD format), if available",
    )
