# Forecast model 20261202-1812

Data 2025-02-18 to 2026-11-28; held-out test = the last 45 days (validation for early stopping = the 45 days before). One global LightGBM model per horizon across all cities.

| Horizon | Method | MAE | RMSE | Category accuracy | Poor+ hit rate | Poor+ false alarms |
|---|---|---|---|---|---|---|
| +24h | **LightGBM** | 24.9 | 40.2 | 70% | 67% | 28% |
| +24h | Persistence | 27.8 | 47.4 | 69% | 66% | 33% |
| +24h | Same hour yesterday | 35.8 | 58.0 | 62% | 58% | 40% |
| +48h | **LightGBM** | 31.8 | 48.7 | 63% | 56% | 32% |
| +48h | Persistence | 36.8 | 59.0 | 61% | 57% | 41% |
| +48h | Same hour yesterday | 40.9 | 63.9 | 57% | 53% | 44% |

- **+24h:** MAE 10% lower than persistence; the 5%–95% band contained the actual AQI 81% of the time (nominal 90%); 69,236 test forecasts.
- **+48h:** MAE 14% lower than persistence; the 5%–95% band contained the actual AQI 80% of the time (nominal 90%); 66,625 test forecasts.

## Per city (+24h)

256 cities with 50+ test forecasts. The model beats persistence in 195 of them. Median city MAE 21.2.

Hardest cities (highest MAE):

| City | Test forecasts | MAE | Persistence MAE | Category accuracy |
|---|---|---|---|---|
| karnal | 269 | 62.5 | 67.9 | 34% |
| panipat | 279 | 61.6 | 70.8 | 46% |
| hapur | 270 | 61.2 | 66.8 | 41% |
| sirsa | 261 | 59.5 | 65.3 | 51% |
| muzaffarnagar | 296 | 59.0 | 59.5 | 46% |
| baghpat | 260 | 58.2 | 51.2 | 47% |
| meerut | 296 | 57.6 | 56.7 | 45% |
| jind | 263 | 56.3 | 49.4 | 43% |
| greater-noida | 296 | 56.2 | 60.3 | 47% |
| ballabgarh | 250 | 55.1 | 65.7 | 58% |

## Top features (+24h, share of gain)

- aqi_lag0: 57%
- aqi_lag1: 14%
- city: 13%
- aqi_lag3: 5%
- aqi_mean168: 3%
- pm25_lag0: 2%
- rh_pct_target: 1%
- aqi_max24: 1%
- pm25_lag24: 1%
- month: 1%

**Decision:** +24h MAE 24.9 (persistence 27.8)
