"""Streamlit web interface for the kino-agent project.

Allows users to search for movies by English or German title, select multiple cities,
and view OV/OmU (original-version) cinema showtimes.
"""

import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from zoneinfo import ZoneInfo

import httpx
import streamlit as st

from city_normalizer import CityNormalizer
from kino_agent import CinemaSchedule, build_kino_agent
from logging_config import configure_logging
from models import CinemaShowtime
from scrapers import KinoDeClient

configure_logging()
logger = logging.getLogger(__name__)

# Page configuration
st.set_page_config(
    page_title="OV/OmU Cinema Finder",
    page_icon="\U0001f3ac",
    layout="wide",
    initial_sidebar_state="expanded",
)

st.title("\U0001f3ac OV/OmU Cinema Finder")


@st.cache_data(ttl=3600)
def get_all_cities() -> list[str]:
    """Cache city names, not an open HTTP client."""
    with CityNormalizer() as normalizer:
        return normalizer.get_city_names()


def search_movie_in_city(city: str, movie_title: str) -> CinemaSchedule:
    """Search for a movie in a single city."""
    try:
        with KinoDeClient(city_name=city) as client:
            agent = build_kino_agent(
                scrape_listings=client.scrape_listings,
                retry_backoff_s=0.0,
            )
            return agent.find_original_screenings(movie_title, city)
    except (ValueError, RuntimeError, httpx.HTTPError) as exc:
        logger.warning(
            "Search initialization failed for %s (%s)",
            city,
            type(exc).__name__,
        )
        return CinemaSchedule(
            movie_name=movie_title,
            city=city,
            status="search_failed",
            message="Cinema data could not be loaded. Please try again later.",
        )


def display_schedule(schedule: CinemaSchedule, city: str) -> None:
    """Display a single city's results."""
    for warning in schedule.warnings:
        st.warning(f"**{city}**: {warning}")

    if schedule.failed_cinemas:
        names = ", ".join(schedule.failed_cinemas)
        st.warning(f"**{city}**: Results are incomplete. Could not check: {names}.")

    if schedule.status in ("upcoming", "past", "no_screenings"):
        st.info(f"**{city}**: {schedule.message}")
        return

    if schedule.status != "ok":
        st.warning(f"**{city}**: {schedule.message}")
        return

    if not schedule.listings:
        st.info(f"**{city}**: No OV/OmU screenings found for '{schedule.movie_name}'")
        return

    st.subheader(f"\U0001f4cd {city}")
    german_tz = ZoneInfo("Europe/Berlin")
    now = datetime.now(german_tz)
    today = now.date()

    # Group listings by cinema name
    cinemas: dict[tuple[str, str], list[CinemaShowtime]] = {}
    for listing in schedule.listings:
        if listing.cinema_id is not None:
            cinema_key = ("id", listing.cinema_id)
        elif listing.cinema_url:
            cinema_key = ("url", listing.cinema_url)
        else:
            cinema_key = ("name", listing.cinema_name)

        cinemas.setdefault(cinema_key, []).append(listing)

    for listings_for_cinema in sorted(
        cinemas.values(),
        key=lambda listings: (
            listings[0].cinema_name.casefold(),
            listings[0].cinema_id or "",
        ),
    ):
        cinema_name = listings_for_cinema[0].cinema_name

        with st.container(border=True):
            # Cinema name and URL
            cinema_url = listings_for_cinema[0].cinema_url
            if cinema_url:
                st.markdown(f"### [\U0001f4fd {cinema_name}]({cinema_url})")
            else:
                st.markdown(f"### \U0001f4fd {cinema_name}")

            # Group by version with tabs
            version_listings = {}
            for listing in listings_for_cinema:
                version = listing.language_version or "Unknown"
                if version not in version_listings:
                    version_listings[version] = listing

            tab_names = [
                "\U0001f3a5 OV" if version == "OV" else f"\U0001f4c4 {version}"
                for version in sorted(version_listings)
            ]

            tabs = st.tabs(tab_names)

            for tab, version in zip(tabs, sorted(version_listings.keys())):
                listing = version_listings[version]

                with tab, st.container(gap="medium"):
                    for date_str in sorted(listing.showtimes_by_date.keys()):
                        times = sorted(listing.showtimes_by_date[date_str])
                        date_obj = datetime.strptime(date_str, "%Y-%m-%d").date()

                        # Format date nicely
                        date_formatted = date_obj.strftime("%a, %b %d").replace(
                            " 0", " "
                        )
                        if date_obj == today:
                            date_label = f"📅 {date_formatted} (Today)"
                        elif date_obj > today:
                            date_label = f"📅 {date_formatted} (Upcoming)"
                        else:
                            date_label = f"📅 {date_formatted} (Past)"

                        # Display times as columns/badges
                        with st.container(gap="xsmall"):
                            st.markdown(f"**{date_label}**")

                            cols = st.columns(len(times), gap="small")

                            for col, time in zip(cols, times):
                                screening_at = datetime.strptime(
                                    f"{date_str} {time}", "%Y-%m-%d %H:%M"
                                ).replace(tzinfo=german_tz)

                                with col:
                                    if screening_at < now:
                                        st.markdown(f"~~{time}~~")
                                    else:
                                        st.markdown(
                                            f"<div style='background-color: #E8E8E8; "
                                            "padding: 8px 12px; border-radius: 4px; "
                                            "text-align: center; font-size: 14px; "
                                            "font-weight: 500; color: black;'>"
                                            f"{time}</div>",
                                            unsafe_allow_html=True,
                                        )

                    st.write("")


def toggle_quick_city(city_name: str) -> None:
    selected: list[str] = list(st.session_state.get("city_selector", []))

    if city_name in selected:
        selected.remove(city_name)
    else:
        selected.append(city_name)

    st.session_state["city_selector"] = selected


# Main UI
with st.sidebar:
    st.header("Search Settings")

    movie_title = st.text_input(
        "Movie title (English or German):",
        placeholder="e.g., Sense and Sensibility",
    )

    st.subheader("Select Cities")

    try:
        all_cities = get_all_cities()

        st.markdown("**Quick select:**")
        col1, col2, col3 = st.columns(3)

        # Initialize session state if needed
        if "city_selector" not in st.session_state:
            st.session_state.city_selector = []

        selected = st.session_state.city_selector

        cities_config = [
            (col1, "Frankfurt", "Frankfurt am Main", "btn_frankfurt"),
            (col2, "Berlin", "Berlin", "btn_berlin"),
            (col3, "Munich", "München", "btn_munich"),
        ]

        for col, label, city_name, key in cities_config:
            with col:
                is_selected = city_name in selected
                button_label = f"✓ {label}" if is_selected else label

                st.button(
                    button_label,
                    use_container_width=True,
                    key=key,
                    on_click=toggle_quick_city,
                    args=(city_name,),
                    disabled=city_name not in all_cities,
                )

        st.markdown("**Or select multiple cities:**")
        selected_cities = st.multiselect(
            "Cities:",
            options=all_cities,
            key="city_selector",
        )

    except ValueError, RuntimeError, httpx.HTTPError:
        st.error("The city list could not be loaded. Please try again later.")
        selected_cities = []

    search_button = st.button(
        "\U0001f50d Search Showtimes", type="primary", use_container_width=True
    )

# Main content area
if search_button:
    if not movie_title:
        st.error("\U0001f6ab Please enter a movie title")
    elif not selected_cities:
        st.error("\U0001f6ab Please select at least one city")
    else:
        progress_bar = st.progress(0)
        status_text = st.empty()

        results = {}
        errors = []

        with ThreadPoolExecutor(max_workers=3) as executor:
            futures = {
                executor.submit(search_movie_in_city, city, movie_title): city
                for city in selected_cities
            }

            for completed, future in enumerate(as_completed(futures), start=1):
                city = futures[future]
                try:
                    schedule = future.result()
                    if schedule:
                        results[city] = schedule
                    else:
                        errors.append(f"{city}: Could not retrieve results")
                except (ValueError, RuntimeError) as e:
                    errors.append(f"{city}: {e!s}")

                progress_bar.progress(completed / len(selected_cities))
                status_text.text(
                    f"Searched {completed}/{len(selected_cities)} cities..."
                )

        progress_bar.empty()
        status_text.empty()

        st.subheader(f"Results for '{movie_title}'")

        if not results and errors:
            st.error("\U0001f6ab Could not retrieve results from any city")
            for error in errors:
                st.write(f"- {error}")
        else:
            if results:
                ok_results = {k: v for k, v in results.items() if v.status == "ok"}
                other_results = {k: v for k, v in results.items() if v.status != "ok"}

                if ok_results:
                    st.success(
                        f"\U00002705 Found showtimes in {len(ok_results)} city/cities"
                    )
                    for city in sorted(ok_results.keys()):
                        display_schedule(ok_results[city], city)

                if other_results:
                    informational_results = {
                        city: schedule
                        for city, schedule in other_results.items()
                        if schedule.status in ("past", "upcoming", "no_screenings")
                    }
                    for city in sorted(informational_results):
                        display_schedule(informational_results[city], city)

                    error_results = {
                        city: schedule
                        for city, schedule in other_results.items()
                        if schedule.status not in ("past", "upcoming", "no_screenings")
                    }
                    if error_results:
                        st.subheader("Other Cities")
                        for city in sorted(error_results):
                            display_schedule(error_results[city], city)

            if errors:
                st.markdown("---")
                with st.expander("\U000026a0 Errors"):
                    for error in errors:
                        st.write(f"- {error}")

else:
    st.markdown(
        "Find original-version (OV / OmU) cinema showtimes across German cities."
    )
    st.markdown(
        """
    ### How to use:

    1. **Enter a movie title** (in English or German)
    2. **Select cities** where you want to find showtimes
    3. **Click "Search Showtimes"** to find original-version cinemas

    ### What you'll see:

    - **OV** (Originalversion): Original audio, no subtitles indicated
    - **OmU** (Original mit Untertiteln): Original audio with subtitles; language not specified
    - **OmEU**: Original audio with English subtitles

    > Note: Dubbed versions (German) are filtered out by default.

    ### Examples:

    - "Sense and Sensibility" → "Sinn und Sinnlichkeit"
    - "Klara and the Sun" → "Klara und die Sonne"
    - "Inception" → "Inception"
    """
    )
