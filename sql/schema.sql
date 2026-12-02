-- Air Quality & Health Impact Analyzer: Postgres schema (Supabase).
-- Run once in the Supabase SQL editor. Replace both passwords first.
-- Breakpoints mirror src/aqi/aqi_calc.py; verify against the official CPCB table.

-- ===== Schema and types =====
CREATE SCHEMA IF NOT EXISTS aq;
CREATE TYPE aq.aqi_category AS ENUM
  ('Good','Satisfactory','Moderate','Poor','Very Poor','Severe');

-- ===== Reference =====
CREATE TABLE aq.dim_city (
  city_id        smallint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  slug           text UNIQUE NOT NULL,
  name           text NOT NULL,
  state          text NOT NULL,
  lat            double precision NOT NULL,
  lon            double precision NOT NULL,
  station_count  smallint NOT NULL DEFAULT 0,
  valid_days     integer  NOT NULL DEFAULT 0,
  coverage_score real,
  has_forecast   boolean  NOT NULL DEFAULT false,
  updated_at     timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE aq.dim_station (
  station_id   text PRIMARY KEY,
  city_id      smallint NOT NULL REFERENCES aq.dim_city,
  name         text NOT NULL,
  lat          double precision,
  lon          double precision,
  source       text NOT NULL CHECK (source IN ('cpcb','openaq')),
  is_active    boolean NOT NULL DEFAULT true,
  last_seen_at timestamptz
);
CREATE INDEX ON aq.dim_station (city_id);

CREATE TABLE aq.dim_pollutant (
  code       text PRIMARY KEY,
  label      text NOT NULL,
  unit       text NOT NULL,
  avg_hours  smallint NOT NULL,
  avg_method text NOT NULL CHECK (avg_method IN ('mean','max_rolling_8h'))
);

CREATE TABLE aq.dim_aqi_breakpoint (
  pollutant_code text REFERENCES aq.dim_pollutant,
  category       aq.aqi_category,
  conc_lo        real NOT NULL,
  conc_hi        real,            -- NULL = open-ended (Severe)
  idx_lo         smallint NOT NULL,
  idx_hi         smallint NOT NULL,
  PRIMARY KEY (pollutant_code, category)
);

CREATE TABLE aq.dim_holiday (
  holiday_date  date,
  name          text,
  has_fireworks boolean NOT NULL DEFAULT false,
  PRIMARY KEY (holiday_date, name)
);

-- ===== Raw (7 days) =====
CREATE TABLE aq.raw_pollution (
  raw_id      bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  source      text NOT NULL,
  fetched_at  timestamptz NOT NULL DEFAULT now(),
  request_key text NOT NULL,
  payload     jsonb NOT NULL
);
CREATE INDEX ON aq.raw_pollution (fetched_at);

CREATE TABLE aq.raw_weather (LIKE aq.raw_pollution INCLUDING ALL);

-- ===== Facts =====
CREATE TABLE aq.fct_city_hourly (
  city_id    smallint NOT NULL REFERENCES aq.dim_city,
  ts         timestamptz NOT NULL,
  pm25_ugm3 real, pm10_ugm3 real, no2_ugm3 real, so2_ugm3 real,
  o3_ugm3 real, nh3_ugm3 real, co_mgm3 real,
  pm25_24h real, pm10_24h real, no2_24h real, so2_24h real, nh3_24h real,
  co_8h_max real, o3_8h_max real,
  si_pm25 smallint, si_pm10 smallint, si_no2 smallint, si_so2 smallint,
  si_o3 smallint, si_co smallint, si_nh3 smallint,
  aqi                 smallint CHECK (aqi BETWEEN 0 AND 500),
  category            aq.aqi_category,
  main_pollutant      text REFERENCES aq.dim_pollutant,
  aqi_valid           boolean  NOT NULL DEFAULT false,
  pollutants_reported smallint NOT NULL DEFAULT 0,
  station_count       smallint NOT NULL DEFAULT 0,
  temp_c real, rh_pct real, wind_kmh real, wind_dir_deg real, rain_mm real, blh_m real,
  is_interpolated     boolean NOT NULL DEFAULT false,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (city_id, ts)
);
CREATE INDEX ON aq.fct_city_hourly (ts DESC) WHERE aqi_valid;

CREATE TABLE aq.fct_city_daily (
  city_id        smallint NOT NULL REFERENCES aq.dim_city,
  day            date NOT NULL,
  aqi_mean       smallint,
  aqi_max        smallint,
  category       aq.aqi_category,
  main_pollutant text REFERENCES aq.dim_pollutant,
  valid_hours    smallint NOT NULL DEFAULT 0,
  pm25_mean real, pm10_mean real,
  temp_mean_c real, wind_mean_kmh real, rain_sum_mm real,
  PRIMARY KEY (city_id, day)
);

CREATE TABLE aq.fct_weather_forecast (
  city_id   smallint NOT NULL REFERENCES aq.dim_city,
  issued_at timestamptz NOT NULL,
  target_ts timestamptz NOT NULL,
  temp_c real, rh_pct real, wind_kmh real, wind_dir_deg real, rain_mm real, blh_m real,
  PRIMARY KEY (city_id, issued_at, target_ts)
);

CREATE TABLE aq.fct_fires_daily (
  day         date,
  state       text,
  fire_count  integer NOT NULL,
  frp_sum_mw  real,
  PRIMARY KEY (day, state)
);

-- ===== Models, forecasts, jobs =====
CREATE TABLE aq.ops_model (
  model_version        text PRIMARY KEY,
  trained_at           timestamptz NOT NULL DEFAULT now(),
  train_start          date NOT NULL,
  train_end            date NOT NULL,
  val_mae_24h real, val_mae_48h real, baseline_mae_24h real, val_category_acc_24h real,
  hf_path              text NOT NULL,
  is_live              boolean NOT NULL DEFAULT false
);
CREATE UNIQUE INDEX ops_model_one_live ON aq.ops_model (is_live) WHERE is_live;

CREATE TABLE aq.fct_forecast (
  city_id         smallint NOT NULL REFERENCES aq.dim_city,
  issued_at       timestamptz NOT NULL,
  horizon_h       smallint NOT NULL CHECK (horizon_h IN (24, 48)),
  target_ts       timestamptz NOT NULL,
  aqi_at_issue    smallint,
  aqi_pred        smallint NOT NULL,
  aqi_lo          smallint,
  aqi_hi          smallint,
  category_pred   aq.aqi_category NOT NULL,
  confidence_word text CHECK (confidence_word IN ('likely','may','could be either')),
  drivers         jsonb,
  model_version   text NOT NULL REFERENCES aq.ops_model,
  aqi_actual      smallint,
  category_actual aq.aqi_category,
  abs_error       smallint,
  scored_at       timestamptz,
  PRIMARY KEY (city_id, issued_at, horizon_h)
);
CREATE INDEX ON aq.fct_forecast (target_ts) WHERE scored_at IS NULL;

CREATE TABLE aq.ops_job_run (
  run_id        bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  job           text NOT NULL,
  started_at    timestamptz NOT NULL DEFAULT now(),
  finished_at   timestamptz,
  status        text NOT NULL CHECK (status IN ('running','success','partial','failed')),
  cities_ok     smallint,
  cities_failed smallint,
  rows_written  integer,
  error         text,
  gh_run_url    text
);

-- ===== Views =====
CREATE VIEW aq.v_city_latest AS
SELECT DISTINCT ON (h.city_id)
       c.slug, c.name, c.state, c.lat, c.lon,
       h.ts, h.aqi, h.category, h.main_pollutant,
       EXTRACT(EPOCH FROM now() - h.ts) / 3600 AS hours_old
FROM aq.fct_city_hourly h JOIN aq.dim_city c USING (city_id)
WHERE h.aqi_valid AND h.ts > now() - interval '24 hours'
ORDER BY h.city_id, h.ts DESC;

CREATE VIEW aq.v_forecast_latest AS
SELECT DISTINCT ON (f.city_id, f.horizon_h)
       c.slug, f.horizon_h, f.issued_at, f.target_ts,
       f.aqi_pred, f.aqi_lo, f.aqi_hi, f.category_pred,
       f.confidence_word, f.drivers, f.model_version
FROM aq.fct_forecast f JOIN aq.dim_city c USING (city_id)
ORDER BY f.city_id, f.horizon_h, f.issued_at DESC;

CREATE VIEW aq.v_forecast_accuracy_30d AS
SELECT c.slug, f.horizon_h,
       avg(f.abs_error)::real                               AS mae,
       avg((f.category_pred = f.category_actual)::int)::real AS category_acc,
       avg(abs(f.aqi_at_issue - f.aqi_actual))::real         AS baseline_mae,
       count(*)                                             AS n_scored
FROM aq.fct_forecast f JOIN aq.dim_city c USING (city_id)
WHERE f.scored_at IS NOT NULL AND f.target_ts > now() - interval '30 days'
GROUP BY c.slug, f.horizon_h;

CREATE VIEW aq.v_city_hourly_recent AS
SELECT c.slug, h.ts, h.aqi, h.category, h.main_pollutant, h.aqi_valid,
       h.pm25_ugm3, h.pm10_ugm3, h.no2_ugm3, h.so2_ugm3, h.o3_ugm3, h.co_mgm3, h.nh3_ugm3,
       h.si_pm25, h.si_pm10, h.si_no2, h.si_so2, h.si_o3, h.si_co, h.si_nh3,
       h.temp_c, h.rh_pct, h.wind_kmh, h.rain_mm
FROM aq.fct_city_hourly h JOIN aq.dim_city c USING (city_id)
WHERE h.ts > now() - interval '90 days';

CREATE VIEW aq.v_data_freshness AS
SELECT l.latest_ts,
       (EXTRACT(EPOCH FROM now() - l.latest_ts) / 60)::int AS minutes_old,
       (SELECT status FROM aq.ops_job_run
         WHERE job = 'hourly_ingest' ORDER BY started_at DESC LIMIT 1) AS last_job_status
FROM (SELECT max(ts) AS latest_ts FROM aq.fct_city_hourly WHERE aqi_valid) l;

-- ===== Seed: pollutants and CPCB breakpoints (verify before use) =====
INSERT INTO aq.dim_pollutant VALUES
 ('pm25','PM2.5','µg/m³',24,'mean'), ('pm10','PM10','µg/m³',24,'mean'),
 ('no2','NO2','µg/m³',24,'mean'),    ('so2','SO2','µg/m³',24,'mean'),
 ('nh3','NH3','µg/m³',24,'mean'),    ('co','CO','mg/m³',8,'max_rolling_8h'),
 ('o3','O3','µg/m³',8,'max_rolling_8h');

INSERT INTO aq.dim_aqi_breakpoint VALUES
 ('pm25','Good',0,30,0,50),     ('pm25','Satisfactory',31,60,51,100), ('pm25','Moderate',61,90,101,200),
 ('pm25','Poor',91,120,201,300), ('pm25','Very Poor',121,250,301,400), ('pm25','Severe',251,NULL,401,500),
 ('pm10','Good',0,50,0,50),     ('pm10','Satisfactory',51,100,51,100), ('pm10','Moderate',101,250,101,200),
 ('pm10','Poor',251,350,201,300), ('pm10','Very Poor',351,430,301,400), ('pm10','Severe',431,NULL,401,500),
 ('no2','Good',0,40,0,50),      ('no2','Satisfactory',41,80,51,100),  ('no2','Moderate',81,180,101,200),
 ('no2','Poor',181,280,201,300), ('no2','Very Poor',281,400,301,400),  ('no2','Severe',401,NULL,401,500),
 ('so2','Good',0,40,0,50),      ('so2','Satisfactory',41,80,51,100),  ('so2','Moderate',81,380,101,200),
 ('so2','Poor',381,800,201,300), ('so2','Very Poor',801,1600,301,400), ('so2','Severe',1601,NULL,401,500),
 ('o3','Good',0,50,0,50),       ('o3','Satisfactory',51,100,51,100),  ('o3','Moderate',101,168,101,200),
 ('o3','Poor',169,208,201,300),  ('o3','Very Poor',209,748,301,400),   ('o3','Severe',749,NULL,401,500),
 ('co','Good',0,1.0,0,50),      ('co','Satisfactory',1.1,2.0,51,100), ('co','Moderate',2.1,10,101,200),
 ('co','Poor',10.1,17,201,300),  ('co','Very Poor',17.1,34,301,400),   ('co','Severe',34.1,NULL,401,500),
 ('nh3','Good',0,200,0,50),     ('nh3','Satisfactory',201,400,51,100), ('nh3','Moderate',401,800,101,200),
 ('nh3','Poor',801,1200,201,300), ('nh3','Very Poor',1201,1800,301,400), ('nh3','Severe',1801,NULL,401,500);

-- ===== Roles and security =====
CREATE ROLE pipeline_writer LOGIN PASSWORD 'change-me-writer';
CREATE ROLE app_reader      LOGIN PASSWORD 'change-me-reader';

GRANT USAGE ON SCHEMA aq TO pipeline_writer, app_reader;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA aq TO pipeline_writer;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA aq TO pipeline_writer;
GRANT SELECT ON aq.v_city_latest, aq.v_forecast_latest, aq.v_forecast_accuracy_30d,
                aq.v_city_hourly_recent, aq.v_data_freshness, aq.dim_city
      TO app_reader;

DO $$
DECLARE t text;
BEGIN
  FOR t IN SELECT tablename FROM pg_tables WHERE schemaname = 'aq' LOOP
    EXECUTE format('ALTER TABLE aq.%I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('CREATE POLICY pipeline_all ON aq.%I TO pipeline_writer USING (true) WITH CHECK (true)', t);
  END LOOP;
END $$;
CREATE POLICY app_read ON aq.dim_city FOR SELECT TO app_reader USING (true);
