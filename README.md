# Air Quality & Health Impact Analyzer

Live, all-India air quality: hourly AQI for every city with a CPCB monitoring
station, 24–48 hour forecasts, and plain-language health advice.

> Status: **in progress.** Phase 1 (setup, schema) and Phase 2 (hourly
> ingestion from OpenAQ + Open-Meteo) are built and tested against live data.
> Next: Clean + AQI wiring checks, historical backfill, forecasting, dashboard.

## How it works

- **Ingestion** (GitHub Actions, hourly): the CPCB network via OpenAQ (~497 stations,
  ~265 cities) and weather from Open-Meteo. The hourly run takes about 9 minutes
  because OpenAQ allows 60 requests a minute.
- **Storage**: Supabase Postgres keeps the last 90 days hourly plus daily data
  and forecasts; full history lives as Parquet on Hugging Face.
- **AQI**: the CPCB National AQI method, in `src/aqi/aqi_calc.py`.
- **Forecast**: one LightGBM model for all cities, +24h and +48h.
- **App**: Streamlit, reading only the `aq.v_*` views.

## Setup

```bash
uv sync
cp .env.example .env        # fill in your keys
uv run pytest -q
```

Create the database by running `sql/schema.sql` in the Supabase SQL editor
(change both role passwords first), then seed cities:

```bash
uv run python jobs/seed_cities.py
uv run python jobs/hourly_ingest.py --limit 25   # quick live test
```

GitHub secrets needed: `DATABASE_URL`, `OPENAQ_API_KEY`.

## Repo layout

```
src/aqi/        config, db, sources/, clean, aqi_calc, health (features, model next)
jobs/           scheduled and one-off jobs
app/            Streamlit pages
sql/schema.sql  Postgres schema, views, roles
tests/          pytest; DB tests run when TEST_DATABASE_URL is set
```

## Data sources

CPCB (via data.gov.in), OpenAQ, Open-Meteo, NASA FIRMS. Independent student
project; not affiliated with CPCB or any government body.
