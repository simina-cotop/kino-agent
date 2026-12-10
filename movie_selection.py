from dataclasses import dataclass, field

from models import MovieCandidate, MovieMetadata


@dataclass
class MovieSearchState:
    query: str
    candidates: list[MovieCandidate] = field(default_factory=list)
    searched: bool = False
    selected_id: int | None = None
    metadata: MovieMetadata | None = None


def unique_exact_candidate(
    query: str,
    candidates: list[MovieCandidate],
) -> MovieCandidate | None:
    def normalize(title: str) -> str:
        return "".join(
            character for character in title.casefold() if character.isalnum()
        )

    wanted = normalize(query)
    if not wanted:
        return None

    matches = {
        candidate.tmdb_id: candidate
        for candidate in candidates
        if wanted
        in {
            normalize(candidate.title),
            normalize(candidate.original_title),
        }
    }

    return next(iter(matches.values())) if len(matches) == 1 else None


def candidate_label(candidate: MovieCandidate) -> str:
    year = (
        str(candidate.release_year)
        if candidate.release_year is not None
        else "year unknown"
    )
    label = f"{candidate.title} ({year})"

    if candidate.original_title and candidate.original_title != candidate.title:
        label += f" — {candidate.original_title}"

    return label
