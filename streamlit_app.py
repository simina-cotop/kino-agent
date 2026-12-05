"""Streamlit web interface for the kino-agent project.

Allows users to search for movies by English or German title, select multiple cities,
and view OV/OmU (original-version) cinema showtimes.
"""

import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from typing import Optional
from zoneinfo import ZoneInfo

import streamlit as st

from city_normalizer import CityNormalizer
from kino_agent import CinemaSchedule, build_kino_agent
from scrapers import KinoDeClient

# Configure logging
logging.basicConfig(level=logging.INFO, format="%(levelname)-8s %(message)s")
logger = logging.getLogger(__name__)

# Page configuration
st.set_page_config(
    page_title="OV/OmU Cinema Finder",
    page_icon="\U0001f3ac",
    layout="wide",
    initial_sidebar_state="expanded",
)

st.title("\U0001f3ac OV/OmU Cinema Finder")


@st.cache_resource
def get_city_normalizer():
    """Cache city normalizer to avoid repeated API calls."""
    return CityNormalizer()


@st.cache_resource
def get_all_cities():
    """Cache all available cities."""
    normalizer = get_city_normalizer()
    return sorted(normalizer._fetch_cities().values())


def search_movie_in_city(city: str, movie_title: str) -> Optional[CinemaSchedule]:
    """Search for a movie in a single city."""
    try:
        client = KinoDeClient(city_name=city)
        agent = build_kino_agent(
            is_released=client.is_released,
            scrape_listings=client.scrape_listings,
            retry_backoff_s=0.0,
        )
        return agent.find_original_screenings(movie_title, city)
    except ValueError as e:
        logger.error(f"Error searching for '{movie_title}' in {city}: {e}")
        return None
    except RuntimeError as e:
        logger.error(f"Agent error for '{movie_title}' in {city}: {e}")
        return None


def display_schedule(schedule: CinemaSchedule, city: str) -> None:
    """Display a single city's results."""
    if schedule.status != "ok":
        st.warning(f"**{city}**: {schedule.message}")
        return

    if not schedule.listings:
        st.info(f"**{city}**: No OV/OmU screenings found for '{schedule.movie_name}'")
        return

    st.subheader(f"\U0001f4cd {city}")

    for listing in schedule.listings:
        with st.container(border=True):
            col1, col2, col3 = st.columns([2, 1, 2])

            with col1:
                if listing.cinema_url:
                    st.markdown(f"**[{listing.cinema_name}]({listing.cinema_url})**")
                else:
                    st.markdown(f"**{listing.cinema_name}**")

            with col2:
                version_badge = (
                    "\U0001f3a5 OV"
                    if listing.language_version == "OV"
                    else "\U0001f4c4 OmU"
                )
                st.markdown(version_badge)

            with col3:
                # Group showtimes by date
                if listing.showtimes_by_date:
                    for date_str, times in sorted(listing.showtimes_by_date.items()):
                        # Check if date is in past or future
                        date_obj = datetime.strptime(date_str, "%Y-%m-%d").date()
                        german_tz = ZoneInfo("Europe/Berlin")
                        today = datetime.now(german_tz).date()

                        if date_obj < today:
                            status = " (Past)"
                            times_str = ", ".join(sorted(times))
                            st.caption(f"{date_str}{status}: {times_str}")
                        else:
                            status = " (Upcoming)" if date_obj > today else " (Today)"
                            times_str = ", ".join(sorted(times))
                            st.code(f"{date_str}{status}: {times_str}", language="text")
                else:
                    times_str = ", ".join(listing.showtimes)
                    st.code(times_str, language="text")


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

                if st.button(button_label, use_container_width=True, key=key):
                    st.session_state.city_selector = [city_name]
                    st.rerun()

        st.markdown("**Or select multiple cities:**")
        selected_cities = st.multiselect(
            "Cities:",
            options=all_cities,
            key="city_selector",
        )

    except ValueError as e:
        st.error(f"Failed to load cities: {e}")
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

            completed = 0
            for future in as_completed(futures):
                city = futures[future]
                try:
                    schedule = future.result()
                    if schedule:
                        results[city] = schedule
                    else:
                        errors.append(f"{city}: Could not retrieve results")
                except (ValueError, RuntimeError) as e:
                    errors.append(f"{city}: {str(e)}")

                completed += 1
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
                    st.subheader("Other Cities")
                    for city in sorted(other_results.keys()):
                        display_schedule(other_results[city], city)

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

    - **OV** (Originalversion): Original language, no subtitles
    - **OmU** (Original mit Untertiteln): Original language, German subtitles

    > Note: Dubbed versions (German) are filtered out by default.

    ### Examples:

    - "Sense and Sensibility" → "Sinn und Sinnlichkeit"
    - "Klara and the Sun" → "Klara und die Sonne"
    - "Inception" → "Inception"
    """
    )
