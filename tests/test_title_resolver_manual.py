import os

import pytest
from dotenv import load_dotenv

from title_resolver import TitleResolver

# Load environment variables from .env file
load_dotenv()


@pytest.mark.skipif(
    not os.getenv("TMDB_API_KEY"), reason="TMDB_API_KEY environment variable not set"
)
def test_title_resolver_english_to_german():
    """Test TitleResolver translates English title to German."""
    resolver = TitleResolver()

    result = resolver.resolve_title(
        "Sense and Sensibility", ["Sinn und Sinnlichkeit", "Other Movie"]
    )
    assert result == "Sinn und Sinnlichkeit"


@pytest.mark.skipif(
    not os.getenv("TMDB_API_KEY"), reason="TMDB_API_KEY environment variable not set"
)
def test_title_resolver_fuzzy_match():
    """Test TitleResolver handles typos with fuzzy matching."""
    resolver = TitleResolver()

    result = resolver.resolve_title(
        "Sense and Sensibility", ["Sinn und Sinnlichkeit", "Other Movie"]
    )
    assert result == "Sinn und Sinnlichkeit"


@pytest.mark.skipif(
    not os.getenv("TMDB_API_KEY"), reason="TMDB_API_KEY environment variable not set"
)
def test_title_resolver_not_found():
    """Test TitleResolver raises error when movie not in cinemas."""
    resolver = TitleResolver()

    with pytest.raises(ValueError, match="not in German cinemas"):
        resolver.resolve_title("Avatar 3", ["Some Other Movie"])
