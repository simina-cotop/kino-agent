# OV/OmU Cinema Finder

A Streamlit application for exploring original-version cinema showtimes
across German cities.

The app runs in **demo mode by default**, using fictional movies, cinemas,
and showtimes. No API key is needed to explore the interface.

## Features

- **Multi-city searches:** Select Berlin, Frankfurt am Main, and Munich
  using quick-select buttons.
- **Movie suggestions:** Exact, unique titles search immediately.
  Non-exact or ambiguous queries offer suggestions for confirmation.
- **Language-version tabs:** Showtimes are grouped by city, cinema,
  and language version.
- **Clear outcomes:** Demonstrates available screenings, upcoming releases,
  past screenings, no results, and incomplete cinema coverage.
- **Persistent results:** Previous results remain visible while choosing
  another suggested movie.
- **Offline demo:** Movie suggestions, metadata, and showtimes are generated
  locally without external API requests.

### Cinema showtimes

Results grouped by city and cinema, with separate tabs for OV, OmU,
and OmEU screenings.

![Demo search results for The Last Lighthouse in Frankfurt, showing language-version tabs and screening times](NewScreenshot1.png)

### Interactive demo

The starting screen includes city selection and example searches
for exploring different scenarios.

![Demo starting screen with city-selection buttons, example searches, and usage instructions](NewScreenshot2.png)

All movies, cinemas, and showtimes shown are fictional.

## Language versions

| Label    | Meaning                                                      |
| -------- | ------------------------------------------------------------ |
| **OV**   | Original audio; no subtitles indicated                       |
| **OmU**  | Original audio with subtitles; subtitle language unspecified |
| **OmEU** | Original audio with English subtitles                        |

Dubbed and unknown-language classifications are excluded from
original-version results.

## Getting started

### Requirements

- Python 3.14 or higher
- [uv](https://docs.astral.sh/uv/getting-started/installation/)

### Installation

1. Clone the repository:

   ```sh
   git clone https://github.com/simina-cotop/kino-agent.git
   cd kino-agent
   ```

2. Install dependencies, including development tools:

   ```sh
   uv sync --group dev
   ```

3. Start the demo:

   ```sh
   uv run streamlit run streamlit_app.py
   ```

4. Open the local URL displayed in the terminal.

The app starts in demo mode by default. No `.env` file, TMDb account,
or API key is required.

```sh
KINO_MODE=demo uv run streamlit run streamlit_app.py
```

## Try the demo

All demo film names, cinema names, identifiers, and schedules are synthetic.
City names are real, but the displayed screenings are not.

| Search                | What it demonstrates                                         |
| --------------------- | ------------------------------------------------------------ |
| `The Last Lighthouse` | Exact match with OV, OmU, and OmEU tabs                      |
| `lighthouse`          | Multiple movie suggestions                                   |
| `orbit 3`             | Non-exact suggestion followed by an upcoming-release message |
| `Winter Letters`      | Screenings in Berlin, but none in the other demo cities      |
| `Paper Moons`         | Available screenings with an incomplete-coverage warning     |
| `Yesterday's Lantern` | Past-screening message                                       |

Demo dates are generated relative to the current date. Schedules vary
between cities and language versions.

## How it works

The interface uses movie candidates to identify the intended film, then
passes selected metadata and cinema listings through a LangGraph workflow.

The workflow validates listings, handles retry decisions, filters
original-version screenings, and classifies the result.

In demo mode, synthetic data replaces the external data sources.
The same agent processes the demo listings.

### Project structure

| File                 | Responsibility                                             |
| -------------------- | ---------------------------------------------------------- |
| `streamlit_app.py`   | Streamlit interface, interactions, and result rendering    |
| `demo_backend.py`    | Synthetic movie candidates, metadata, and cinema schedules |
| `movie_selection.py` | Movie-selection state and exact-match decisions            |
| `kino_agent.py`      | Validation, retries, filtering, and result classification  |
| `models.py`          | Pydantic models shared between components                  |
| `title_resolver.py`  | TMDb candidate search and movie-metadata integration       |
| `scrapers.py`        | kino.de cinema-listing integration                         |
| `city_normalizer.py` | City-name normalization for the live integration           |
| `errors.py`          | Domain-specific exceptions                                 |
| `logging_config.py`  | Logging configuration                                      |
| `tests/`             | Offline automated tests, including a demo app test         |

### Technology

- **Streamlit** for the interface
- **LangGraph** for the processing workflow
- **Pydantic** for data validation
- **HTTPX** for external HTTP integrations
- **pytest**, **Pyright**, and **Ruff** for testing and code quality
- **uv** for dependency management

## Development

### Install dependencies

```sh
uv sync --group dev
```

### Set up pre-commit hooks

Install the Git hooks once after cloning the repository:

```sh
uv run pre-commit install
```

The hooks run automatically when you create a commit. Some hooks may modify
files; review and stage those changes before committing again.

To run the hooks against all files manually:

```sh
uv run pre-commit run --all-files
```

### Run checks

```sh
uv run ruff format --check .
uv run ruff check .
uv run pyright
uv run pytest -q
```

### Apply formatting

```sh
uv run ruff format .
```

### Test the demo

```sh
uv run pytest tests/test_demo_backend.py -q
```

The test suite uses synthetic data and mocked responses rather than
requiring real API credentials. Demo tests block HTTPX requests to detect
unexpected external access.

## Contributing

Contributions, bug reports, and suggestions are welcome.

- Use demo mode for development and UI testing.
- Describe reproduction steps and expected behavior when reporting a bug.
- Add or update tests for behavior changes.
- Run the formatting, linting, type-checking, and test commands before
  opening a pull request.
- Never commit API keys, `.env` files, or `.streamlit/secrets.toml`.
- Use synthetic data or mocked responses in tests, not captured credentials
  or production-data dumps.

For larger changes, please open an issue to discuss the approach first.

## External integrations

The repository also contains integration code for TMDb movie metadata
and kino.de cinema listings. These integrations are not used in demo mode.

Use of external services and their data is governed by the respective
providers' terms, permissions, attribution requirements, and usage limits.
The project's code licence does not grant rights to third-party data
or services.

## Limitations

- The demo does not provide real cinema availability or ticket booking.
- The demo searches a small, predefined fictional movie catalogue.
- It demonstrates application behavior, not live-data coverage or freshness.
- Results refresh when a search is run; they do not automatically update
  as time passes.
- For live integrations, cinema matching currently relies on German movie
  titles and cannot fully distinguish identical-title remakes.
- A past release date alone does not establish that a film's cinema run
  has ended.

## Troubleshooting

### A real movie is not found

Demo mode only searches the fictional catalogue listed above.
Try `The Last Lighthouse`, `lighthouse`, or `orbit 3`.

### The app asks for an API key

The demo does not require one. Check whether `KINO_MODE=live` is set
in your environment or `.env` file. Remove that setting, stop Streamlit,
and restart:

```sh
uv run streamlit run streamlit_app.py
```

### Previously displayed showtimes have not changed

Results are retained across interface interactions. Click
**Search Showtimes** to refresh them or apply a new city selection.

## License

The project code is available under the [MIT License](LICENSE).

Third-party dependencies, services, data, and branding remain subject to their respective licences and terms.
