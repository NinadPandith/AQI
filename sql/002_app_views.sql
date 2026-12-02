-- Extra read-only views for the dashboard (run once in the Supabase SQL editor).
-- Safe to re-run: views are replaced, grants are idempotent.

CREATE OR REPLACE VIEW aq.v_city_daily AS
SELECT c.slug, d.day, d.aqi_mean, d.aqi_max, d.category, d.main_pollutant,
       d.valid_hours, d.pm25_mean, d.pm10_mean
FROM aq.fct_city_daily d JOIN aq.dim_city c USING (city_id);

CREATE OR REPLACE VIEW aq.v_forecast_history AS
SELECT c.slug, f.horizon_h, f.issued_at, f.target_ts, f.aqi_at_issue,
       f.aqi_pred, f.aqi_lo, f.aqi_hi, f.category_pred,
       f.aqi_actual, f.category_actual, f.abs_error
FROM aq.fct_forecast f JOIN aq.dim_city c USING (city_id)
WHERE f.target_ts > now() - interval '35 days';

CREATE OR REPLACE VIEW aq.v_forecast_accuracy_overall_30d AS
SELECT f.horizon_h,
       avg(f.abs_error)::real                                AS mae,
       avg((f.category_pred = f.category_actual)::int)::real AS category_acc,
       avg(abs(f.aqi_at_issue - f.aqi_actual))::real          AS baseline_mae,
       count(*)                                              AS n_scored
FROM aq.fct_forecast f
WHERE f.scored_at IS NOT NULL AND f.target_ts > now() - interval '30 days'
GROUP BY f.horizon_h;

CREATE OR REPLACE VIEW aq.v_model_live AS
SELECT model_version, trained_at, train_start, train_end,
       val_mae_24h, val_mae_48h, baseline_mae_24h, val_category_acc_24h
FROM aq.ops_model WHERE is_live;

GRANT SELECT ON aq.v_city_daily, aq.v_forecast_history, aq.v_forecast_accuracy_overall_30d,
                aq.v_model_live
      TO app_reader;
