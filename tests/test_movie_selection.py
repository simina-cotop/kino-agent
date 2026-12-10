from models import MovieCandidate
from movie_selection import (
    MovieSearchState,
    candidate_label,
    unique_exact_candidate,
)


def test_unique_exact_match_ignores_formatting() -> None:
    candidate = MovieCandidate(
        tmdb_id=123,
        title="Dune: Part Three",
    )

    assert unique_exact_candidate("DUNE part three", [candidate]) == candidate


def test_non_exact_match_requires_confirmation() -> None:
    candidate = MovieCandidate(
        tmdb_id=123,
        title="Dune: Part Three",
    )

    assert unique_exact_candidate("dune part 3", [candidate]) is None


def test_identical_title_remakes_require_selection() -> None:
    candidates = [
        MovieCandidate(
            tmdb_id=1,
            title="Example Movie",
            release_year=1980,
        ),
        MovieCandidate(
            tmdb_id=2,
            title="Example Movie",
            release_year=2020,
        ),
    ]

    assert unique_exact_candidate("Example Movie", candidates) is None


def test_original_title_can_match_exactly() -> None:
    candidate = MovieCandidate(
        tmdb_id=123,
        title="Beispielfilm",
        original_title="Example Movie",
    )

    assert unique_exact_candidate("Example Movie", [candidate]) == candidate


def test_blank_query_does_not_match_missing_original_title() -> None:
    candidate = MovieCandidate(
        tmdb_id=123,
        title="Example Movie",
    )

    assert unique_exact_candidate("   ", [candidate]) is None


def test_candidate_label_includes_year_and_original_title() -> None:
    candidate = MovieCandidate(
        tmdb_id=123,
        title="Beispielfilm",
        original_title="Example Movie",
        release_year=2030,
    )

    assert candidate_label(candidate) == ("Beispielfilm (2030) — Example Movie")


def test_new_query_state_has_no_previous_selection() -> None:
    state = MovieSearchState(query="another movie")

    assert state.candidates == []
    assert state.metadata is None
    assert state.selected_id is None
    assert not state.searched
