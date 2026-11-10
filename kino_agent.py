"""Kino agent: finds original-version (OV / OmU) cinema showtimes for a movie.

Pipeline:
    check_release -> scrape_listings -> validate -> (prepare_retry -> scrape ...)
                                                 -> filter_original -> END

External dependencies (release lookup, listings scraper) are injected through
``build_kino_agent`` so the graph can be tested without network access.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal, TypedDict

from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)


# ==========================================
# 1. DATA SCHEMAS (Pydantic)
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
ScheduleStatus = Literal["ok", "unreleased", "invalid_data"]


class CinemaShowtime(BaseModel):
    cinema_name: str = Field(description="Name of the theater, e.g., CineStar Metropolis")
    showtimes: list[str] = Field(description="List of times, e.g., ['17:30', '20:15']")
    # None models a scraper that failed to pick up the tag. Validation catches
    # it and triggers a retry, so downstream nodes can rely on a real value.
    language_version: LanguageVersion | None = Field(
        default=None,
        description="OV, OmU, or DE. None if the scraper could not determine it.",
    )


class CinemaSchedule(BaseModel):
    movie_name: str
    city: str
    listings: list[CinemaShowtime] = Field(default_factory=list)
    status: ScheduleStatus = "ok"
    # Human-readable detail for non-"ok" statuses.
    message: str = ""


# ==========================================
# 2. GRAPH STATE & INJECTED DEPENDENCIES
# ==========================================
class AgentState(TypedDict):
    movie_name: str
    city: str
    # None until the first node that produces a schedule has run.
    schedule: CinemaSchedule | None
    retry_count: int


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
) -> CompiledStateGraph[AgentState, None, AgentState, AgentState]:
    def check_release_date(state: AgentState) -> dict[str, CinemaSchedule]:
        movie_name = state["movie_name"]
        logger.info("[Node 1] Checking German release date for '%s'", movie_name)

        if is_released(movie_name):
            return {}

        return {
            "schedule": CinemaSchedule(
                movie_name=movie_name,
                city=state["city"],
                status="unreleased",
                message="This movie is not out in Germany yet!",
            )
        }


    def scrape(state: AgentState) -> dict[str, CinemaSchedule]:
        movie_name = state["movie_name"]
        city = state["city"]
        attempt = state.get("retry_count", 0) + 1
        logger.info("[Node 2] Searching listings in %s (attempt %d)", city, attempt)

        try:
            listings = scrape_listings(movie_name, city)
        except Exception as exc:  # noqa: BLE001 - any scraper failure is retryable
            logger.warning("[Node 2] Scraper failed: %s", exc)
            return {
                "schedule": CinemaSchedule(
                    movie_name=movie_name,
                    city=city,
                    status="invalid_data",
                    message=f"Scraper failed: {exc}",
                )
            }

        return {"schedule": CinemaSchedule(movie_name=movie_name, city=city, listings=listings)}


    def validate(state: AgentState) -> dict[str, CinemaSchedule]:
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
                )
            }

        # A scraper failure already marked the schedule; nothing to validate.
        if schedule.status == "invalid_data":
            return {}

        missing = [l.cinema_name for l in schedule.listings if l.language_version is None]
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

        return {"schedule": schedule.model_copy(update={"status": "ok", "message": ""})}

    def filter_original(state: AgentState) -> dict[str, CinemaSchedule]:
        """Keep only OV/OmU listings. Runs after validation, so every tag is known."""
        schedule = state.get("schedule")
        if schedule is None:
            return {}

        kept = [l for l in schedule.listings if l.language_version in ORIGINAL_VERSIONS]
        logger.info(
            "[Node 4] Kept %d original-version listing(s), dropped %d dubbed",
            len(kept),
            len(schedule.listings) - len(kept),
        )
        return {"schedule": schedule.model_copy(update={"listings": kept})}


    def prepare_retry(state: AgentState) -> dict[str, int]:
        # Own node rather than router logic: only node return values are
        # written back to graph state.
        retry_count = state.get("retry_count", 0) + 1
        logger.warning("[Retry]  Data invalid, retrying (retries left: %d)", max_retries - retry_count)
        return {"retry_count": retry_count}

    def route_after_release_check(state: AgentState) -> Literal["scrape", "end"]:
        schedule = state.get("schedule")
        if schedule is not None and schedule.status == "unreleased":
            return "end"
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
        config: RunnableConfig = {"recursion_limit": recursion_limit_for(self.max_retries)}
        initial_state: AgentState = {
            "movie_name": movie_name,
            "city": city,
            "schedule": None,
            "retry_count": 0,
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
) -> KinoAgent:
    if max_retries < 0:
        raise ValueError(f"max_retries must be >= 0, got {max_retries}")
    graph = _build_graph(is_released, scrape_listings, max_retries)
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
            CinemaShowtime(cinema_name="Astor Film Lounge", showtimes=["20:00"], language_version="OmU"),
            CinemaShowtime(cinema_name="Harmonie", showtimes=["18:45"], language_version="OV"),
            CinemaShowtime(cinema_name="CineStar", showtimes=["17:15"], language_version=cinestar_version),
        ]


def _print_schedule(schedule: CinemaSchedule) -> None:
    if schedule.status != "ok":
        print(f"Result ({schedule.status}): {schedule.message}")
        return

    if not schedule.listings:
        print(f"No OV/OmU screenings of '{schedule.movie_name}' found in {schedule.city}.")
        return

    print(f"\nOriginal-version screenings of '{schedule.movie_name}' in {schedule.city}:")
    for listing in schedule.listings:
        print(f"- {listing.cinema_name}: {', '.join(listing.showtimes)} ({listing.language_version})")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)-8s %(message)s")
    agent = build_kino_agent(is_released=demo_is_released, scrape_listings=FlakyDemoScraper())

    print("--- Running Test 1: Active Movie ---")
    _print_schedule(agent.find_original_screenings("Sinn und Sinnlichkeit", "Frankfurt"))

    print("\n--- Running Test 2: Unreleased Movie ---")
    _print_schedule(agent.find_original_screenings("Avatar 3", "Frankfurt"))


if __name__ == "__main__":
    main()
