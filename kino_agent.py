"""Kino agent: finds original-version (OV / OmU) cinema showtimes for a movie.

Pipeline:
    check_release -> scrape_listings -> validate -> (prepare_retry -> scrape ...)
                                                 -> filter_original -> END

External dependencies (release lookup, listings scraper) are injected through
``build_kino_agent`` so the graph can be tested without network access.
"""

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, TypedDict
from zoneinfo import ZoneInfo

import httpx
from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from errors import (
    AmbiguousMovieError,
    MetadataUnavailableError,
    MovieNotFoundError,
)
from models import (
    ORIGINAL_VERSIONS,
    CinemaSchedule,
    CinemaShowtime,
    MovieMetadata,
    ScheduleStatus,
    ScrapeResult,
)

logger = logging.getLogger(__name__)


class AgentState(TypedDict):
    movie_name: str
    city: str
    # None until the first node that produces a schedule has run.
    schedule: CinemaSchedule
    retry_count: int


class AgentUpdate(TypedDict, total=False):
    schedule: CinemaSchedule
    retry_count: int


MetadataLookup = Callable[[str], MovieMetadata | None]
Clock = Callable[[], datetime]


def lookup_movie_metadata(movie_name: str) -> MovieMetadata | None:
    from title_resolver import TitleResolver

    return TitleResolver().lookup_metadata(movie_name)


def berlin_now() -> datetime:
    return datetime.now(ZoneInfo("Europe/Berlin"))


# (movie_name, city) -> raw listings. May raise on I/O failure; the graph
# treats an exception like invalid data and retries.
ListingsScraper = Callable[[str, str], ScrapeResult]


DEFAULT_MAX_RETRIES = 2


def recursion_limit_for(max_retries: int) -> int:
    """Worst case: check + (scrape + validate + prepare_retry) * retries + filter.

    Derived from max_retries so raising one can't silently break the other.
    """
    return 3 * max_retries + 6


def _build_graph(
    metadata_lookup: MetadataLookup,
    scrape_listings: ListingsScraper,
    max_retries: int,
    retry_backoff_s: float,
    clock: Clock,
) -> CompiledStateGraph[AgentState, None, AgentState, AgentState]:

    def check_release_date(
        state: AgentState,
    ) -> AgentUpdate:
        release_date: str | None = None
        warnings: list[str] = []

        try:
            metadata = metadata_lookup(state["movie_name"])
            if (
                metadata is not None
                and metadata.german_theatrical_release_date is not None
            ):
                release_date = metadata.german_theatrical_release_date.isoformat()
        except AmbiguousMovieError:
            warnings.append(
                "Movie metadata is ambiguous. Results rely on cinema title matching."
            )
        except (ValueError, RuntimeError, httpx.HTTPError) as exc:
            warnings.append(
                "Release metadata is unavailable. Release-based classification could not be performed."
            )
            logger.warning("Metadata lookup failed (%s)", type(exc).__name__)

        return {
            "schedule": CinemaSchedule(
                movie_name=state["movie_name"],
                city=state["city"],
                release_date=release_date,
                warnings=warnings,
            ),
        }

    def scrape(state: AgentState) -> AgentUpdate:
        base = state["schedule"]

        try:
            result = scrape_listings(state["movie_name"], state["city"])
        except (
            MovieNotFoundError,
            AmbiguousMovieError,
            MetadataUnavailableError,
        ) as exc:
            status: ScheduleStatus
            if isinstance(exc, MovieNotFoundError):
                status = "title_not_found"
            elif isinstance(exc, AmbiguousMovieError):
                status = "ambiguous_title"
            else:
                status = "metadata_unavailable"

            return {
                "schedule": base.model_copy(
                    update={
                        "status": status,
                        "message": str(exc),
                        "listings": [],
                    }
                )
            }
        except (ValueError, RuntimeError, httpx.HTTPError) as exc:
            logger.warning("Cinema search failed (%s)", type(exc).__name__)
            return {
                "schedule": base.model_copy(
                    update={
                        "status": "search_failed",
                        "message": (
                            "Cinema listings could not be retrieved. "
                            "Please try again later."
                        ),
                        "listings": [],
                    }
                )
            }

        return {
            "schedule": base.model_copy(
                update={
                    "status": "ok",
                    "message": "",
                    "listings": result.listings,
                    "failed_cinemas": result.failed_cinemas,
                }
            )
        }

    def validate(state: AgentState) -> AgentUpdate:
        logger.info("[Node 3] Validating data integrity")
        schedule = state["schedule"]

        if schedule.status != "ok":
            return {}

        missing = [
            listing.cinema_name
            for listing in schedule.listings
            if listing.language_version is None
        ]

        if not missing:
            return {}

        logger.warning(
            "[Node 3] Missing language tag at: %s",
            ", ".join(missing),
        )

        return {
            "schedule": schedule.model_copy(
                update={
                    "status": "invalid_data",
                    "message": f"Missing language tag at {', '.join(missing)}.",
                }
            )
        }

    def filter_original(state: AgentState) -> AgentUpdate:
        """Keep original versions and classify searches without future OV/OmU."""
        schedule = state["schedule"]

        kept = [
            listing
            for listing in schedule.listings
            if listing.language_version in ORIGINAL_VERSIONS
        ]

        now = clock()

        def has_future_screenings(listings: list[CinemaShowtime]) -> bool:
            return any(
                datetime.strptime(f"{date_str} {time_str}", "%Y-%m-%d %H:%M").replace(
                    tzinfo=now.tzinfo
                )
                >= now
                for listing in listings
                for date_str, times in listing.showtimes_by_date.items()
                for time_str in times
            )

        try:
            has_future_original = has_future_screenings(kept)
            has_future_any = has_future_screenings(schedule.listings)
        except ValueError:
            return {
                "schedule": schedule.model_copy(
                    update={
                        "status": "invalid_data",
                        "message": "Cinema data contains an invalid screening date or time.",
                        "listings": [],
                    }
                )
            }

        status: ScheduleStatus
        message: str

        if has_future_original:
            status = "ok"
            message = ""
        elif schedule.failed_cinemas:
            status = "no_screenings"
            message = (
                "No future OV/OmU screenings were found in the cinemas "
                "successfully checked. Other cinemas could not be checked."
            )

        elif has_future_any:
            status = "no_screenings"
            message = (
                "Screenings are scheduled, but no future original-version "
                "(OV/OmU) screenings were found in this city."
            )
        else:
            has_recorded_screenings = any(
                times
                for listing in schedule.listings
                for times in listing.showtimes_by_date.values()
            )

            status = "no_screenings"
            message = "No future screenings were found in this city."

            if has_recorded_screenings:
                status = "past"
                message = (
                    "Only past screenings were found in this city; "
                    "no future screenings are currently listed."
                )
            elif schedule.release_date:
                try:
                    release_date = datetime.strptime(
                        schedule.release_date, "%Y-%m-%d"
                    ).date()
                except ValueError:
                    logger.warning("Invalid release date: %s", schedule.release_date)
                else:
                    if release_date > now.date():
                        status = "upcoming"
                        message = (
                            f"The listed release date is {release_date:%d %b %Y}. "
                            "No screenings are currently listed in this city."
                        )
                    else:
                        message = (
                            f"The listed release date was {release_date:%d %b %Y}, "
                            "but no future screenings were found in this city."
                        )

        return {
            "schedule": schedule.model_copy(
                update={
                    "status": status,
                    "message": message,
                    "listings": kept if status == "ok" else [],
                }
            )
        }

    def prepare_retry(state: AgentState) -> AgentUpdate:
        retry_count = state["retry_count"] + 1

        logger.warning(
            "[Retry] Data invalid, retrying (retries left: %d)",
            max_retries - retry_count,
        )

        if retry_backoff_s > 0:
            delay_s = retry_backoff_s * (2.0 ** (retry_count - 1))
            time.sleep(delay_s)

        return {"retry_count": retry_count}

    def route_after_validation(state: AgentState) -> Literal["retry", "filter", "end"]:
        schedule = state["schedule"]

        if schedule.status in (
            "title_not_found",
            "ambiguous_title",
            "metadata_unavailable",
        ):
            return "end"

        if schedule.status == "ok":
            logger.info("[OK] Data validation passed")
            return "filter"

        if state["retry_count"] < max_retries:
            return "retry"

        logger.error("[Stop] Retry limit reached; giving up")
        return "end"

    builder = StateGraph(AgentState)

    builder.add_node("check_release", check_release_date)
    builder.add_node("scrape_listings", scrape)
    builder.add_node("validate", validate)
    builder.add_node("prepare_retry", prepare_retry)
    builder.add_node("filter_original", filter_original)

    builder.add_edge(START, "check_release")
    builder.add_edge("check_release", "scrape_listings")
    builder.add_edge("scrape_listings", "validate")
    builder.add_conditional_edges(
        "validate",
        route_after_validation,
        {"retry": "prepare_retry", "filter": "filter_original", "end": END},
    )
    builder.add_edge("prepare_retry", "scrape_listings")
    builder.add_edge("filter_original", END)

    return builder.compile()


@dataclass(frozen=True)
class KinoAgent:
    """A compiled graph bundled with the runtime config it needs."""

    graph: CompiledStateGraph[AgentState, None, AgentState, AgentState]
    max_retries: int

    def find_original_screenings(self, movie_name: str, city: str) -> CinemaSchedule:
        config: RunnableConfig = {
            "recursion_limit": recursion_limit_for(self.max_retries)
        }

        initial_state: AgentState = {
            "movie_name": movie_name,
            "city": city,
            "schedule": CinemaSchedule(
                movie_name=movie_name,
                city=city,
            ),
            "retry_count": 0,
        }

        output = self.graph.invoke(initial_state, config=config)
        schedule = output.get("schedule")

        if not isinstance(schedule, CinemaSchedule):
            raise TypeError("Agent completed without a valid cinema schedule.")

        return schedule


def build_kino_agent(
    *,
    scrape_listings: ListingsScraper,
    metadata_lookup: MetadataLookup = lookup_movie_metadata,
    clock: Clock = berlin_now,
    max_retries: int = DEFAULT_MAX_RETRIES,
    retry_backoff_s: float = 0.0,
) -> KinoAgent:
    if max_retries < 0:
        raise ValueError(f"max_retries must be >= 0, got {max_retries}")

    graph = _build_graph(
        metadata_lookup=metadata_lookup,
        scrape_listings=scrape_listings,
        max_retries=max_retries,
        retry_backoff_s=retry_backoff_s,
        clock=clock,
    )
    return KinoAgent(graph=graph, max_retries=max_retries)


def _print_schedule(schedule: CinemaSchedule) -> None:
    if schedule.status != "ok":
        print(f"Result ({schedule.status}): {schedule.message}")
        return

    if not schedule.listings:
        print(
            f"No OV/OmU screenings of '{schedule.movie_name}' found in {schedule.city}."
        )
        return

    print(
        f"\nOriginal-version screenings of '{schedule.movie_name}' in {schedule.city}:"
    )
    for listing in schedule.listings:
        print(
            f"- {listing.cinema_name}: {', '.join(listing.showtimes)} ({listing.language_version})"
        )


def main() -> None:
    from scrapers import KinoDeClient

    logging.basicConfig(level=logging.INFO, format="%(levelname)-8s %(message)s")
    city = "Frankfurt am Main"

    with KinoDeClient(city_name=city) as client:
        agent = build_kino_agent(
            scrape_listings=client.scrape_listings,
            retry_backoff_s=2.0,
        )

        for title in (
            "Sense and Sensibility",
            "Klara and the Sun",
            "Avatar 3",
        ):
            print(f"\n--- Searching for {title} in {city} ---")
            _print_schedule(agent.find_original_screenings(title, city))


if __name__ == "__main__":
    main()
