class MovieNotFoundError(ValueError):
    """No matching movie was identified."""


class AmbiguousMovieError(ValueError):
    """Multiple movies or no unique title match."""


class MetadataUnavailableError(RuntimeError):
    """Movie metadata could not be retrieved."""


class CinemaSearchError(RuntimeError):
    """Cinema data could not be retrieved or processed."""


class CityListUnavailableError(RuntimeError):
    """The city list could not be retrieved or processed."""
