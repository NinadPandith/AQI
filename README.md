# Air Quality & Health Impact Analyzer

Live, all-India air quality: hourly AQI for every city with a CPCB monitoring
station, 24–48 hour forecasts, and plain-language health advice.

> Status: **in progress.** Phase 1 (setup and schema) and the core
> AQI / cleaning / health logic are done and tested. Ingestion, backfill,
> forecasting and the dashboard are next.

## How it works

- **Ingestion** (GitHub Actions, hourly): CPCB via data.gov.in, OpenAQ, Open-Meteo.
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
```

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
