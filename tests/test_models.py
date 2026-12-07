import pytest
from pydantic import ValidationError

from models import CinemaShowtime


def test_dates_and_showtimes_are_derived_from_schedule() -> None:
    listing = CinemaShowtime(
        cinema_name="Astor",
        language_version="OV",
        showtimes_by_date={
            "2030-06-17": ["20:00"],
            "2030-06-16": ["20:00", "18:00"],
        },
    )

    assert listing.dates == ["2030-06-16", "2030-06-17"]
    assert listing.showtimes == ["18:00", "20:00"]

    listing.showtimes_by_date["2030-06-16"].append("22:00")

    assert listing.showtimes == ["18:00", "20:00", "22:00"]

    serialized = listing.model_dump()
    assert serialized["dates"] == listing.dates
    assert serialized["showtimes"] == listing.showtimes


def test_duplicate_showtime_input_is_rejected() -> None:
    with pytest.raises(ValidationError, match="extra_forbidden"):
        CinemaShowtime.model_validate(
            {
                "cinema_name": "Astor",
                "showtimes_by_date": {"2030-06-16": ["20:00"]},
                "showtimes": ["18:00"],
            }
        )
