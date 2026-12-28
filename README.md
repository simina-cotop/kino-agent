# OV/OmU Cinema Finder

Find original-version (OV / OmU) cinema showtimes across German cities.

## Interactive demo

The app defaults to demo mode, using fictional movies, cinemas, and
showtimes. No TMDb API key is required, and the demo makes no requests
to TMDb or kino.de.

```sh
KINO_MODE=demo uv run streamlit run streamlit_app.py
```

Try "The Last Lighthouse", "lighthouse", or "orbit 3".
Dates are generated relative to the current date.

The demo illustrates the interface and application logic; it does not
demonstrate live cinema coverage or availability.

Live integration is separate and subject to data-provider permissions.

## Features

- **Original-version filtering**: Shows OV, OmU, and OmEU screenings; German/dubbed and unknown-language screenings are excluded.
- **German release metadata**: Uses TMDb's German theatrical release dates when available.
- **Clear search outcomes**:
  - Shows available future original-version screenings.
  - Identifies upcoming releases when a future German theatrical date is known.
  - Reports historical screenings separately from searches with no listings.
  - Warns when cinema coverage is incomplete or an external service fails.

## What You'll See

- **OV**: Original audio, no subtitles indicated.
- **OmU**: Original audio with subtitles; subtitle language not specified.
- **OmEU**: Original audio with English subtitles.

A past release date does not prove that a movie's cinema run has ended.
When no listings are available, the app reports what it found rather than
assuming the movie is no longer showing everywhere.

## Installation

### Prerequisites

- Python 3.14 or higher
- `uv` package manager ([install here](https://docs.astral.sh/uv/getting-started/installation/))

### Setup

1. Clone or download the repository:

   ```bash
   git clone https://github.com/simina-cotop/kino-agent.git
   cd kino-agent
   ```

2. Install dependencies:
   `uv sync`

3. Get a free TMDb API key at [themoviedb.org/settings/api](https://themoviedb.org/settings/api)
   - Create a free account
   - Request an API key (free tier available)

4. Create a `.env` file in the project root:

   ```dotenv
   TMDB_API_KEY=your_api_key_here
   ```

   Keep this file private and do not commit your API key.

## Running the App

```bash
uv run streamlit run streamlit_app.py
```

## Usage

1. **Enter an exact German, English, or original movie title**
   - Capitalization and punctuation differences are ignored.
   - Similar titles and typos are not automatically substituted.
   - Movies with identical titles may be rejected as ambiguous; year/movie selection is not yet supported.

2. **Select cities** where you want to find showtimes
   - Use quick-select buttons for Frankfurt, Berlin, or Munich
   - Or use the multi-select dropdown for cities currently available through kino.de
   - Select multiple cities to search in parallel

3. **Click "Search Showtimes"** to find original-version cinemas

4. **Review results** organized by city and cinema
   - Each cinema shows available OV/OmU showtimes
   - Tabs separate original-version and subtitled versions
   - Click cinema names to visit their kino.de pages
   - Past showtimes are shown with strikethrough

## Architecture

### Data Flow

The agent looks up movie metadata, retrieves city cinema listings through `KinoDeClient`, validates the results, and filters original-version screenings before returning them to the Streamlit UI.

The title resolver maps exact German, English, or original titles to German cinema titles without automatically substituting similar movies.

### Key Components

- `streamlit_app.py`: Web interface built with Streamlit
- `kino_agent.py`: LangGraph pipeline for data validation and filtering
- `scrapers.py`: kino.de API client for fetching live showtimes
- `title_resolver.py`: Exact title resolution and TMDb German theatrical release metadata
- `city_normalizer.py`: Fuzzy city name matching (cities available through kino.de)
- `models.py`: Pydantic data models for type safety

### Technology Stack

- Streamlit: Web UI framework
- LangGraph: Agentic workflow orchestration
- Pydantic: Data validation
- httpx: HTTP client
- TMDb API: Movie metadata and release dates
- kino.de APIs: German cinema showtimes

## Testing & CI/CD

```bash
uv run pytest -q
uv run pyright
uv run ruff check .
uv run pre-commit run --all-files
```

- GitHub Actions workflows run on every push

## Limitations & Notes

- **Coverage**: Only searches German cinemas (via kino.de)
- **Language versions**: Only OV, OmU, and OmEU are shown; dubbed and unknown-language screenings are excluded
- **Data freshness**: Showtimes are fetched live from kino.de
- **Timezone**: All times are converted to Europe/Berlin

## Troubleshooting

### TMDb is not configured or metadata is unavailable

- Make sure `.env` exists in the project root and contains `TMDB_API_KEY`.
- Verify that your TMDb API key is valid.
- Restart the app after changing environment variables.
- For deployment, configure the key through the hosting platform's secret management.
- The offline test suite does not require a real TMDb API key.

### Movie not found or title is ambiguous

- Try the exact German, English, or original title.
- Similar titles are deliberately not selected automatically.
- Movies with identical titles cannot currently be distinguished through a year/movie selector.

### "No OV/OmU screenings found"

- The movie may only have dubbed versions in that city
- Try other cities
- Wait for more showtimes to be released

## License

MIT License. See LICENSE file for details. TODO

## Acknowledgments

- kino.de for German cinema data
- The Movie Database (TMDb) for movie metadata
- Streamlit for the web framework
- LangGraph for agentic workflows

---

**Last updated**: December 2026
