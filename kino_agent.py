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
from typing import Literal, TypedDict

import httpx
from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from models import (
    ORIGINAL_VERSIONS,
    CinemaSchedule,
    CinemaShowtime,
    LanguageVersion,
)

logger = logging.getLogger(__name__)


# ==========================================
# 2. GRAPH STATE & INJECTED DEPENDENCIES
# ==========================================
class AgentState(TypedDict):
    movie_name: str
    city: str
    # None until the first node that produces a schedule has run.
    schedule: CinemaSchedule | None
    retry_count: int
    release_date: str | None


# movie_name -> True if the film is currently released in Germany.
ReleaseChecker = Callable[[str], bool]

# (movie_name, city) -> raw listings. May raise on I/O failure; the graph
# treats an exception like invalid data and retries.
ListingsScraper = Callable[[str, str], list[CinemaShowtime]]

DEFAULT_MAX_RETRIES = 2


def recursion_limit_for(max_retries: int) -> int:
    """Worst case: check + (scrape + validate + prepare_retry) * retries + filter.

    Derived from max_retries so raising one can't silently break the other.
    """
    return 3 * max_retries + 6


# ==========================================
# 3. GRAPH
# Nodes are closures over the injected dependencies. Each node returns a
# *partial* state update that LangGraph merges into the shared state; mutating
# the incoming `state` dict directly is not reliable. Routers only choose the
# next edge and never update state.
# ==========================================


def _build_graph(
    is_released: ReleaseChecker,
    scrape_listings: ListingsScraper,
    max_retries: int,
    retry_backoff_s: float,
) -> CompiledStateGraph[AgentState, None, AgentState, AgentState]:
    def check_release_date(state: AgentState) -> dict[str, str | None]:
        movie_name = state["movie_name"]
        logger.info("[Node 1] Checking if movie exists and getting release date")

        from title_resolver import TitleResolver

        release_date = None
        try:
            resolver = TitleResolver()
            # Try to get release date from TMDb
            _, release_date = resolver._lookup_tmdb(movie_name)
            if release_date:
                logger.info("Found release date: %s", release_date)
        except (ValueError, RuntimeError) as exc:
            logger.debug("Could not fetch release date: %s", exc)

        # Always proceed to scrape; we'll determine status based on actual showtimes
        return {"release_date": release_date}

    def scrape(state: AgentState) -> dict[str, CinemaSchedule | str | None]:
        movie_name = state["movie_name"]
        city = state["city"]
        attempt = state.get("retry_count", 0) + 1
        logger.info("[Node 2] Searching listings in %s (attempt %d)", city, attempt)

        try:
            listings = scrape_listings(movie_name, city)
        except (ValueError, RuntimeError, httpx.HTTPError) as exc:
            logger.warning("[Node 2] Scraper failed: %s", exc)
            return {
                "schedule": CinemaSchedule(
                    movie_name=movie_name,
                    city=city,
                    status="invalid_data",
                    message=f"Scraper failed: {exc}",
                    release_date=state.get("release_date"),
                ),
                "release_date": state.get("release_date"),
            }

        return {
            "schedule": CinemaSchedule(
                movie_name=movie_name,
                city=city,
                listings=listings,
                release_date=state.get("release_date"),
            ),
            "release_date": state.get("release_date"),
        }

    def validate(state: AgentState) -> dict[str, CinemaSchedule | str | None]:
        logger.info("[Node 3] Validating data integrity")
        schedule = state.get("schedule")

        # Unreachable in the current topology (scrape always sets a schedule),
        # but keeps the node safe if edges change later.
        if schedule is None:
            return {
                "schedule": CinemaSchedule(
                    movie_name=state["movie_name"],
                    city=state["city"],
                    status="invalid_data",
                    message="No cinema schedule was produced.",
                    release_date=state.get("release_date"),
                ),
                "release_date": state.get("release_date"),
            }

        # A scraper failure already marked the schedule; nothing to validate.
        if schedule.status == "invalid_data":
            return {"release_date": state.get("release_date")}

        missing = [
            l.cinema_name for l in schedule.listings if l.language_version is None
        ]
        if missing:
            logger.warning("[Node 3] Missing language tag at: %s", ", ".join(missing))
            # model_copy keeps the node pure: never mutate the object already in state.
            return {
                "schedule": schedule.model_copy(
                    update={
                        "status": "invalid_data",
                        "message": f"Missing language tag at {', '.join(missing)}.",
                    }
                )
            }

        return {
            "schedule": schedule.model_copy(update={"status": "ok", "message": ""}),
            "release_date": state.get("release_date"),
        }

    def filter_original(state: AgentState) -> dict[str, CinemaSchedule | str | None]:
        """Keep only OV/OmU listings. Runs after validation, so every tag is known."""
        schedule = state.get("schedule")
        if schedule is None:
            return {"release_date": state.get("release_date")}

        kept = [l for l in schedule.listings if l.language_version in ORIGINAL_VERSIONS]
        logger.info(
            "[Node 4] Kept %d original-version listing(s), dropped %d dubbed",
            len(kept),
            len(schedule.listings) - len(kept),
        )

        # If no OV/OmU found, check if movie is completely upcoming or in the past
        if not kept:
            from datetime import datetime
            from zoneinfo import ZoneInfo

            german_tz = ZoneInfo("Europe/Berlin")
            today = datetime.now(german_tz).date()

            has_future_showtime = False
            has_any_showtime = False
            status = "invalid_data"
            message = f"No OV/OmU screenings found for '{schedule.movie_name}'"

            for listing in schedule.listings:
                for date_str in listing.showtimes_by_date:
                    has_any_showtime = True
                    date_obj = datetime.strptime(date_str, "%Y-%m-%d").date()
                    if date_obj >= today:
                        has_future_showtime = True
                        break
                if has_future_showtime:
                    break

            if has_any_showtime:
                if has_future_showtime:
                    status = "upcoming"
                    message = "Movie is upcoming but no original-version screenings available yet."
                else:
                    status = "past"
                    message = "No more future screenings are available; the movie is in the past."
            else:
                # No showtimes found, check release date to classify
                release_date = state.get("release_date")
                if release_date:
                    try:
                        release_obj = datetime.strptime(release_date, "%Y-%m-%d").date()
                        if release_obj > today:
                            status = "upcoming"
                            message = "Movie is upcoming but no original-version screenings available yet."
                        else:
                            status = "past"
                            message = "No more future screenings are available; the movie is in the past."
                    except ValueError:
                        status = "invalid_data"
                        message = "Could not parse release date."

            return {
                "schedule": schedule.model_copy(
                    update={
                        "status": status,
                        "message": message,
                        "listings": [],
                        "release_date": state.get("release_date"),
                    }
                ),
                "release_date": state.get("release_date"),
            }
        return {
            "schedule": schedule.model_copy(
                update={"listings": kept, "release_date": state.get("release_date")}
            ),
            "release_date": state.get("release_date"),
        }

    def prepare_retry(state: AgentState) -> dict[str, int | str | None]:
        retry_count = state.get("retry_count", 0) + 1
        logger.warning(
            "[Retry]  Data invalid, retrying (retries left: %d)",
            max_retries - retry_count,
        )
        if retry_backoff_s > 0:
            # Exponential backoff so a real site isn't hammered: 2s, 4s, 8s, ...
            time.sleep(retry_backoff_s * 2 ** (retry_count - 1))  # type: ignore[arg-type]
        return {"retry_count": retry_count, "release_date": state.get("release_date")}

    def route_after_release_check(state: AgentState) -> Literal["scrape", "end"]:
        return "scrape"

    def route_after_validation(state: AgentState) -> Literal["retry", "filter", "end"]:
        schedule = state.get("schedule")
        if schedule is not None and schedule.status == "ok":
            logger.info("[OK]     Data validation passed")
            return "filter"

        if state.get("retry_count", 0) < max_retries:
            return "retry"

        logger.error("[Stop]   Retry limit reached; giving up with invalid data")
        return "end"

    builder = StateGraph(AgentState)

    builder.add_node("check_release", check_release_date)
    builder.add_node("scrape_listings", scrape)
    builder.add_node("validate", validate)
    builder.add_node("prepare_retry", prepare_retry)
    builder.add_node("filter_original", filter_original)

    builder.add_edge(START, "check_release")
    builder.add_conditional_edges(
        "check_release",
        route_after_release_check,
        {"scrape": "scrape_listings", "end": END},
    )
    builder.add_edge("scrape_listings", "validate")
    builder.add_conditional_edges(
        "validate",
        route_after_validation,
        {"retry": "prepare_retry", "filter": "filter_original", "end": END},
    )
    builder.add_edge("prepare_retry", "scrape_listings")
    builder.add_edge("filter_original", END)

    return builder.compile()


# ==========================================
# 4. PUBLIC API
# ==========================================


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
            "schedule": None,
            "retry_count": 0,
            "release_date": None,
        }

        output = self.graph.invoke(initial_state, config=config)
        schedule = output.get("schedule")
        if schedule is None:
            raise RuntimeError("Agent completed without producing a schedule.")
        return schedule


def build_kino_agent(
    *,
    is_released: ReleaseChecker,
    scrape_listings: ListingsScraper,
    max_retries: int = DEFAULT_MAX_RETRIES,
    retry_backoff_s: float = 0.0,
) -> KinoAgent:
    if max_retries < 0:
        raise ValueError(f"max_retries must be >= 0, got {max_retries}")
    graph = _build_graph(is_released, scrape_listings, max_retries, retry_backoff_s)
    return KinoAgent(graph=graph, max_retries=max_retries)


# ==========================================
# 5. DEMO STAND-INS
# Replace with real implementations. Kept here so the module runs standalone.
# ==========================================

_UNRELEASED_TITLES = frozenset({"avatar 3"})


def demo_is_released(movie_name: str) -> bool:
    lowered = movie_name.lower()
    return not any(title in lowered for title in _UNRELEASED_TITLES)


class FlakyDemoScraper:
    """Drops CineStar's language tag on the first call and recovers afterwards.

    This exercises the retry path end to end without any network access.
    """

    def __init__(self) -> None:
        self.calls = 0

    def __call__(self, movie_name: str, city: str) -> list[CinemaShowtime]:
        self.calls += 1
        cinestar_version: LanguageVersion | None = "DE" if self.calls > 1 else None
        return [
            CinemaShowtime(
                cinema_name="Astor Film Lounge",
                showtimes=["20:00"],
                language_version="OmU",
            ),
            CinemaShowtime(
                cinema_name="Harmonie", showtimes=["18:45"], language_version="OV"
            ),
            CinemaShowtime(
                cinema_name="CineStar",
                showtimes=["17:15"],
                language_version=cinestar_version,
            ),
        ]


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
    client = KinoDeClient(city_name="Frankfurt am Main")
    agent = build_kino_agent(
        is_released=client.is_released,
        scrape_listings=client.scrape_listings,
        retry_backoff_s=2.0,  # be polite to the real site between retries
    )

    print("--- Running Test 1: Active Movie ---")
    _print_schedule(
        agent.find_original_screenings("Sense and Sensibility", "FRANKFURT")
    )

    print("--- Running Test 2: Active Movie ---")
    _print_schedule(agent.find_original_screenings("Klara and the Sun", "mainz"))

    print("\n--- Running Test 3: Unreleased Movie ---")
    _print_schedule(agent.find_original_screenings("Avatar 3", "Frankfurt"))


if __name__ == "__main__":
    main()
