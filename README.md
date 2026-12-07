# OV/OmU Cinema Finder

Find original-version (OV / OmU) cinema showtimes across German cities.

## Features

- **Multi-language search**: Enter movie titles in English or German
- **Fuzzy matching**: Automatically handles typos and finds close matches
- **TMDb integration**: Leverages The Movie Database for title translation and release date lookup
- **Multi-city search**: Search across multiple German cities simultaneously with parallel processing
- **Smart filtering**: Only shows original-version (OV) and German-subtitled (OmU) screenings; dubbed versions are filtered out
- **Release date detection**: Automatically classifies movies as:
  - **Current**: Active OV/OmU screenings available
  - **Upcoming**: Movie has future showtimes but no OV/OmU versions yet
  - **Past**: Movie is no longer showing in German cinemas
- **Real-time data**: Fetches live showtimes from kino.de
- **Cinema links**: Direct links to each cinema's kino.de page

## What You'll See

- **OV** (Originalversion): Original language, no subtitles
- **OmU** (Original mit Untertiteln): Original language, German subtitles

## Installation

### Prerequisites

- Python 3.11 or higher
- `uv` package manager ([install here](https://docs.astral.sh/uv/getting-started/installation/))

### Setup

1. Clone or download the repository:

   ```bash
   git clone https://github.com/yourusername/kino-agent.git
   cd kino-agent
   ```

2. Install dependencies:
   `uv sync`

3. Get a free TMDb API key at [themoviedb.org/settings/api](https://themoviedb.org/settings/api)

- Create a free account
- Request an API key (free tier available)

4. Create a `.env` file in the project root:

```
   TMDB_API_KEY=your_api_key_here
```

## Running the App

```bash
uv run streamlit run streamlit_app.py
```

## Usage

1. **Enter a movie title** (English or German, typos are OK)
   - Examples: "Sense and Sensibility", "Inception", "Dune: Part Three"

2. **Select cities** where you want to find showtimes
   - Use quick-select buttons for Frankfurt, Berlin, or Munich
   - Or use the multi-select dropdown for any of 862 German cities
   - Select multiple cities to search in parallel

3. **Click "Search Showtimes"** to find original-version cinemas

4. **Review results** organized by city and cinema
   - Each cinema shows available OV/OmU showtimes
   - Tabs separate original-version and subtitled versions
   - Click cinema names to visit their kino.de pages
   - Past showtimes are shown with strikethrough

## Architecture

### Data Flow

User Input → Title Resolver → German Title + Release Date → KinoDeClient → Raw Showtimes → LangGraph Agent → OV/OmU Screenings → Streamlit UI

### Key Components

- `streamlit_app.py`: Web interface built with Streamlit
- `kino_agent.py`: LangGraph pipeline for data validation and filtering
- `scrapers.py`: kino.de API client for fetching live showtimes
- `title_resolver.py`: TMDb integration for English→German title translation
- `city_normalizer.py`: Fuzzy city name matching (862 German cities)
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
- **Language versions**: Only OV and OmU are shown; dubbed (DE) versions are filtered
- **Rate limiting**: The app respects kino.de's rate limits with polite delays
- **Data freshness**: Showtimes are fetched live from kino.de
- **Timezone**: All times are converted to Europe/Berlin

## Troubleshooting

### "TMDB_API_KEY environment variable not set"

- Make sure `.env` file exists in the project root
- Verify the API key is correct (get one at https://themoviedb.org/settings/api)
- If using GitHub Actions, add the secret to your repository

### "Movie not found"

- Try different title variations (English/German)
- The title may not be in German cinemas yet
- Check if it's showing only as dubbed (DE)

### "No OV/OmU screenings found"

- The movie may only have dubbed versions in that city
- Try other cities
- Wait for more showtimes to be released

## License

MIT License. See LICENSE file for details.

## Acknowledgments

- kino.de for German cinema data
- The Movie Database (TMDb) for movie metadata
- Streamlit for the web framework
- LangGraph for agentic workflows

---

**Last updated**: December 2026
