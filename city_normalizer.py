"""Normalize user city input to official kino.de city names."""

import logging
from collections.abc import Sequence
from difflib import get_close_matches
from types import TracebackType
from typing import Self

import httpx

from errors import CityListUnavailableError

logger = logging.getLogger(__name__)


class CityNormalizer:
    """Maps user input to official city names from kino.de."""

    BASE_URL = "https://www.kino.de"

    def __init__(
        self,
        timeout_s: float = 10.0,
        *,
        http_client: httpx.Client | None = None,
        city_names: Sequence[str] | None = None,
    ) -> None:
        self._owns_client: bool = http_client is None
        self._client: httpx.Client = (
            http_client
            if http_client is not None
            else httpx.Client(
                timeout=timeout_s,
                headers={"User-Agent": "kino-agent/0.1 (personal project)"},
            )
        )
        self._cities: dict[str, str] | None = (
            {name.casefold(): name for name in city_names}
            if city_names is not None
            else None
        )

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        _exc_type: type[BaseException] | None,
        _exc: BaseException | None,
        _traceback: TracebackType | None,
    ) -> None:
        self.close()

    def get_city_names(self) -> list[str]:
        """Return official city names without exposing the internal mapping."""
        return sorted(self._fetch_cities().values())

    def _fetch_cities(self) -> dict[str, str]:
        if self._cities is not None:
            return self._cities

        try:
            response = self._client.get(f"{self.BASE_URL}/api/cinema-program/entity")
            response.raise_for_status()
            data = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise CityListUnavailableError(
                "The city list could not be retrieved."
            ) from exc

        if not isinstance(data, dict):
            raise CityListUnavailableError("Invalid city-list response.")

        entries = data.get("cities")
        if not isinstance(entries, list):
            raise CityListUnavailableError("Invalid city-list response.")

        cities: dict[str, str] = {}

        for entry in entries:
            if not isinstance(entry, dict):
                raise CityListUnavailableError("Invalid city entry.")

            name = entry.get("name")
            if not isinstance(name, str) or not name.strip():
                raise CityListUnavailableError("Invalid city name.")

            cities[name.casefold()] = name

        self._cities = cities
        return cities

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
        wanted = user_input.strip().casefold()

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
