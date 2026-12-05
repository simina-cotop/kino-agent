"""Normalize user city input to official kino.de city names."""

import logging
from difflib import get_close_matches

import httpx

logger = logging.getLogger(__name__)


class CityNormalizer:
    """Maps user input to official city names from kino.de."""

    BASE_URL = "https://www.kino.de"

    def __init__(self, timeout_s: float = 10.0):
        self._client = httpx.Client(
            base_url=self.BASE_URL,
            timeout=timeout_s,
            headers={"User-Agent": "kino-agent/0.1 (personal project)"},
        )
        self._cities: dict[str, str] | None = (
            None  # maps lowercase name → official name
        )

    def _fetch_cities(self) -> dict[str, str]:
        """Fetch all cities from kino.de and return name mapping."""
        if self._cities is not None:
            return self._cities

        response = self._client.get("/api/cinema-program/entity")
        response.raise_for_status()
        data = response.json()

        # Build mapping: lowercase name → official name
        self._cities = {}
        for city in data.get("cities", []):
            official_name = city.get("name", "")
            if official_name:
                self._cities[official_name.casefold()] = official_name

        logger.info("Loaded %d cities from kino.de", len(self._cities))
        return self._cities

    def normalize(self, user_input: str) -> str:
        """
        Resolve user input to official city name.

        Args:
            user_input: User's city name (can be abbreviated, wrong case, etc.)

        Returns:
            Official city name from kino.de

        Raises:
            ValueError: If city not found
        """
        cities = self._fetch_cities()
        wanted = user_input.casefold()

        # Exact match (case-insensitive)
        if wanted in cities:
            return cities[wanted]

        # Fuzzy match
        matches = get_close_matches(wanted, cities.keys(), n=1, cutoff=0.6)
        if matches:
            return cities[matches[0]]

        raise ValueError(
            f"City '{user_input}' not found. Available cities: {', '.join(sorted(cities.values())[:10])}..."
        )
