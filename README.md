# Air Quality & Health Impact Analyzer

Live, all-India air quality: hourly AQI for every city with a CPCB monitoring
station, 24–48 hour forecasts, and plain-language health advice.

> Status: **in progress.** Phase 1 (setup, schema) and Phase 2 (hourly
> ingestion from OpenAQ + Open-Meteo) are built and tested against live data.
> Status: hourly pipeline, history backfill, forecast model and dashboard are built.

## How it works

- **Ingestion** (GitHub Actions, hourly): the CPCB network via OpenAQ (~497 stations,
  ~265 cities) and weather from Open-Meteo. The hourly run takes about 9 minutes
  because OpenAQ allows 60 requests a minute.
- **Storage**: Supabase Postgres keeps the last 90 days hourly plus daily data
  and forecasts; full history lives as Parquet files in this repo's `data` release.
- **AQI**: the CPCB National AQI method, in `src/aqi/aqi_calc.py`.
- **Forecast** (daily at 7 AM IST, retrained weekly): one LightGBM model for all
  cities, +24h and +48h, with a 5–95% range. On the last 45 days of held-out data the
  +24h error is 24.9 AQI points vs 27.8 for "tomorrow equals today"
  ([full report](reports/model_eval.md)).
- **App**: Streamlit, reading only the `aq.v_*` views.

## Setup

```bash
uv sync
cp .env.example .env        # fill in your keys
uv run pytest -q
```

Create the database by running `sql/schema.sql` and then `sql/002_app_views.sql`
in the Supabase SQL editor (change both role passwords first), then seed cities:

```bash
uv run python jobs/seed_cities.py
uv run python jobs/hourly_ingest.py --limit 25   # quick live test
```

GitHub secrets needed: `DATABASE_URL`, `OPENAQ_API_KEY`.

### Dashboard

```bash
APP_DATABASE_URL=postgresql://app_reader...  uv run streamlit run app/main.py
```

On Streamlit Community Cloud: main file `app/main.py`, Python 3.12, and the secret
`APP_DATABASE_URL` (the read-only `app_reader` connection). `app/requirements.txt`
lists what Cloud installs.

## Repo layout

```
src/aqi/        config, db, sources/, clean, aqi_calc, health, features, model
jobs/           hourly ingest, daily forecast, weekly retrain, backfill
app/            Streamlit app: main.py, views/, messages.py (all copy), data.py
sql/            schema.sql (tables, views, roles), 002_app_views.sql (dashboard views)
reports/        model evaluation
tests/          pytest; DB tests run when TEST_DATABASE_URL is set
```

## Data sources

CPCB (via data.gov.in), OpenAQ, Open-Meteo, NASA FIRMS. Independent student
project; not affiliated with CPCB or any government body.
