"""Train, evaluate, save and use the forecast models.

One global LightGBM model per horizon (+24h, +48h) across all cities, plus
10th / 90th percentile models for the uncertainty band.

Split (time-based, never shuffled), counted back from the last hour of data:
    train | val (45 days, early stopping) | test (60 days, the reported numbers)
After evaluation the live model is refitted on all data with the same number
of trees, so it knows the latest season.
"""

from __future__ import annotations

import gzip
import json
from dataclasses import dataclass, field
from pathlib import Path

import lightgbm as lgb
import numpy as np
import pandas as pd

from aqi import features as F
from aqi.aqi_calc import category

TEST_DAYS = 45
VAL_DAYS = 45
ISSUE_EVERY_H = 3  # train on every 3rd issue hour; neighbouring hours add little
QUANTILES = {"lo": 0.05, "hi": 0.95}  # 10/90 covered only ~72% on the winter test set
POOR = 201  # Poor or worse starts at AQI 201
EDGES = (50, 100, 200, 300, 400)

PARAMS = {
    "objective": "regression_l1",
    "learning_rate": 0.05,
    "num_leaves": 63,
    "min_data_in_leaf": 200,
    "feature_fraction": 0.8,
    "bagging_fraction": 0.8,
    "bagging_freq": 1,
    "lambda_l2": 1.0,
    "verbose": -1,
    "num_threads": 0,
}
MAX_ROUNDS = 3000


# ---------- data ----------


def dataset(
    hourly: pd.DataFrame,
    cities: pd.DataFrame,
    holidays: pd.DataFrame,
    horizon: int,
    city_order: list[str] | None = None,
) -> pd.DataFrame:
    X = F.build(hourly, cities, holidays, horizon, city_order=city_order)
    ts = X.index.get_level_values("ts")
    return X[ts.hour % ISSUE_EVERY_H == 1 % ISSUE_EVERY_H]  # keeps 01 UTC, the daily issue hour


def split(X: pd.DataFrame, horizon: int) -> dict[str, pd.DataFrame]:
    """Split on the target time so no test target is seen in training."""
    target_ts = X.index.get_level_values("ts") + pd.Timedelta(hours=horizon)
    end = target_ts.max()
    test_start = end - pd.Timedelta(days=TEST_DAYS)
    val_start = test_start - pd.Timedelta(days=VAL_DAYS)
    gap = pd.Timedelta(hours=horizon)  # issue times whose target falls in the next part
    issue = X.index.get_level_values("ts")
    return {
        "train": X[target_ts < val_start],
        "val": X[(target_ts >= val_start) & (target_ts < test_start) & (issue >= val_start - gap)],
        "test": X[target_ts >= test_start],
    }


# ---------- training ----------


def _lgb_data(X: pd.DataFrame, ref: lgb.Dataset | None = None) -> lgb.Dataset:
    return lgb.Dataset(
        X[F.FEATURES], X["target"], categorical_feature=F.CATEGORICAL, reference=ref,
        free_raw_data=False,
    )  # fmt: skip


def fit_point(parts: dict[str, pd.DataFrame]) -> lgb.Booster:
    train = _lgb_data(parts["train"])
    val = _lgb_data(parts["val"], ref=train)
    return lgb.train(
        PARAMS, train, MAX_ROUNDS, valid_sets=[val],
        callbacks=[lgb.early_stopping(100, verbose=False)],
    )  # fmt: skip


def fit(X: pd.DataFrame, rounds: int, objective: dict) -> lgb.Booster:
    return lgb.train({**PARAMS, **objective}, _lgb_data(X), rounds)


def quantile(alpha: float) -> dict:
    return {"objective": "quantile", "alpha": alpha}


# ---------- evaluation ----------


def metrics(actual: np.ndarray, pred: np.ndarray) -> dict:
    actual, pred = np.asarray(actual, float), np.asarray(pred, float)
    err = pred - actual
    cat_a = [category(a) for a in actual]
    cat_p = [category(p) for p in pred]
    poor = actual >= POOR
    flagged = pred >= POOR
    return {
        "n": int(len(actual)),
        "mae": float(np.mean(np.abs(err))),
        "rmse": float(np.sqrt(np.mean(err**2))),
        "category_acc": float(np.mean([a == p for a, p in zip(cat_a, cat_p, strict=True)])),
        "poor_hit_rate": float(flagged[poor].mean()) if poor.any() else None,
        "poor_false_alarm": float((~poor[flagged]).mean()) if flagged.any() else None,
    }


def baselines(X: pd.DataFrame) -> dict[str, np.ndarray]:
    """Persistence: AQI in h hours = AQI now. Yesterday: AQI 24 h before issue."""
    persistence = X["aqi_lag0"].to_numpy()
    yesterday = X["aqi_lag24"].fillna(X["aqi_lag0"]).to_numpy()
    return {"persistence": persistence, "same_hour_yesterday": yesterday}


def evaluate(models: dict[str, lgb.Booster], X: pd.DataFrame) -> dict:
    """Model vs baselines on X, overall and per city, plus band coverage."""
    pred = predict_frame(models, X)
    actual = X["target"].to_numpy()
    out = {"model": metrics(actual, pred["aqi_pred"])}
    for name, b in baselines(X).items():
        out[name] = metrics(actual, b)
    inside = (actual >= pred["aqi_lo"]) & (actual <= pred["aqi_hi"])
    out["band_coverage"] = float(inside.mean())

    slugs = X.index.get_level_values("slug")
    per = pd.DataFrame(
        {
            "slug": slugs,
            "actual": actual,
            "pred": pred["aqi_pred"].to_numpy(),
            "persist": X["aqi_lag0"].to_numpy(),
        }
    )
    per["cat_ok"] = [
        category(a) == category(p) for a, p in zip(per["actual"], per["pred"], strict=True)
    ]
    out["per_city"] = (
        per.assign(
            err=(per["pred"] - per["actual"]).abs(), perr=(per["persist"] - per["actual"]).abs()
        )
        .groupby("slug")
        .agg(n=("err", "size"), mae=("err", "mean"), persistence_mae=("perr", "mean"),
             category_acc=("cat_ok", "mean"))
        .round(3)
        .reset_index()
        .to_dict(orient="records")
    )  # fmt: skip
    return out


# ---------- prediction ----------


def predict_frame(models: dict[str, lgb.Booster], X: pd.DataFrame) -> pd.DataFrame:
    """aqi_pred, aqi_lo, aqi_hi (clipped to 0–500, band always contains the point)."""
    feats = X[F.FEATURES]
    p = np.clip(models["point"].predict(feats), 0, 500)
    lo = np.clip(models["lo"].predict(feats), 0, 500)
    hi = np.clip(models["hi"].predict(feats), 0, 500)
    return pd.DataFrame(
        {"aqi_pred": p, "aqi_lo": np.minimum(lo, p), "aqi_hi": np.maximum(hi, p)}, index=X.index
    )


# Plain-word drivers (Content Guidelines → Explaining drivers). Key: feature group,
# value: (words when it pushes AQI up, words when it pushes AQI down).
DRIVER_GROUPS = {
    "recent": (F.HISTORY + F.ROLLING, (
        "Recent high levels are carrying over", "Recent cleaner air is carrying over")),
    "wind": (["wind_kmh_target"], (
        "Low wind is trapping pollution", "Strong wind is clearing pollution")),
    "wind_dir": (["wind_dir_sin", "wind_dir_cos"], (
        "Wind direction is bringing in polluted air", "Wind direction is bringing in cleaner air")),
    "mixing": (["blh_m_target"], (
        "A shallow air layer is holding pollution near the ground",
        "A deep air layer is spreading pollution out")),
    "rain": (["rain_mm_target"], (
        "Dry weather is letting pollution build", "Rain is washing pollution out")),
    "temperature": (["temp_c_target"], (
        "Cool air is holding pollution near the ground", "Warm air is helping pollution rise")),
    "humidity": (["rh_pct_target"], (
        "Humid air is thickening the haze", "The humidity level is keeping haze down")),
    "season": (["month"], (
        "This time of year usually brings worse air",
        "This time of year usually brings cleaner air")),
    "time": (["hour", "dow", "weekend"], (
        "The time of day and week usually brings worse air",
        "The time of day and week usually brings cleaner air")),
    "festival": (["festival", "days_to_festival", "days_since_festival"], (
        "Festival fireworks are adding smoke", "No festival smoke is expected")),
    "place": (["city", "lat", "lon", "region"], (
        "This city usually has higher levels than average",
        "This city usually has lower levels than average")),
}  # fmt: skip


def drivers(model: lgb.Booster, X: pd.DataFrame, top: int = 3) -> list[list[dict]]:
    """Top drivers per row from LightGBM's built-in SHAP values (pred_contrib)."""
    contrib = model.predict(X[F.FEATURES], pred_contrib=True)[:, :-1]  # last column = bias
    col = {f: i for i, f in enumerate(F.FEATURES)}
    groups = {g: [col[f] for f in fs] for g, (fs, _) in DRIVER_GROUPS.items()}
    out = []
    for row in contrib:
        scored = [(g, float(row[idx].sum())) for g, idx in groups.items()]
        scored.sort(key=lambda s: abs(s[1]), reverse=True)
        out.append(
            [
                {
                    "driver": g,
                    "direction": "up" if v > 0 else "down",
                    "words": DRIVER_GROUPS[g][1][0 if v > 0 else 1],
                    "shap": round(v, 1),
                }
                for g, v in scored[:top]
                if abs(v) >= 1
            ]
        )
    return out


def confidence_word(pred: float, category_acc: float | None) -> str:
    """Content Guidelines → Confidence words (accuracy = this city's category hit rate)."""
    near_edge = min(abs(pred - e) for e in EDGES) <= 20
    if category_acc is None or category_acc < 0.5 or near_edge:
        return "could be either"
    return "likely" if category_acc >= 0.75 else "may"


# ---------- bundle (what gets saved and uploaded) ----------


@dataclass
class Bundle:
    version: str
    train_start: str
    train_end: str
    cities: list[str]  # the city code order used in training
    models: dict[int, dict[str, lgb.Booster]] = field(default_factory=dict)
    report: dict = field(default_factory=dict)

    def city_accuracy(self, horizon: int) -> dict[str, float]:
        per = self.report.get(str(horizon), {}).get("test", {}).get("per_city", [])
        return {r["slug"]: r["category_acc"] for r in per}

    def save(self, path: Path) -> Path:
        doc = {
            "version": self.version,
            "train_start": self.train_start,
            "train_end": self.train_end,
            "features": F.FEATURES,
            "cities": self.cities,
            "report": self.report,
            "models": {
                str(h): {k: m.model_to_string() for k, m in ms.items()}
                for h, ms in self.models.items()
            },
        }
        path.parent.mkdir(parents=True, exist_ok=True)
        with gzip.open(path, "wt", encoding="utf-8") as f:
            json.dump(doc, f)
        return path

    @classmethod
    def load(cls, path: Path) -> Bundle:
        with gzip.open(path, "rt", encoding="utf-8") as f:
            doc = json.load(f)
        if doc["features"] != F.FEATURES:
            raise ValueError("model was trained with a different feature list; retrain it")
        models = {
            int(h): {k: lgb.Booster(model_str=s) for k, s in ms.items()}
            for h, ms in doc["models"].items()
        }
        return cls(
            doc["version"], doc["train_start"], doc["train_end"], doc["cities"], models,
            doc["report"],
        )  # fmt: skip


def train(
    hourly: pd.DataFrame, cities: pd.DataFrame, holidays: pd.DataFrame, version: str,
    log=print,
) -> Bundle:  # fmt: skip
    """Train and evaluate both horizons, then refit on all data. Returns the bundle."""
    ts = pd.to_datetime(hourly["ts"], utc=True)
    b = Bundle(version, str(ts.min().date()), str(ts.max().date()), sorted(cities["slug"].unique()))
    for h in F.HORIZONS:
        X = dataset(hourly, cities, holidays, h)
        parts = split(X, h)
        log(f"+{h}h: {len(parts['train']):,} train / {len(parts['val']):,} val / "
            f"{len(parts['test']):,} test rows")  # fmt: skip
        point = fit_point(parts)
        rounds = point.best_iteration or point.current_iteration()
        log(f"+{h}h: point model stopped at {rounds} trees")
        trainval = pd.concat([parts["train"], parts["val"]])
        held = {
            "point": point,
            "lo": fit(trainval, rounds, quantile(QUANTILES["lo"])),
            "hi": fit(trainval, rounds, quantile(QUANTILES["hi"])),
        }
        report = {"rounds": rounds, "test": evaluate(held, parts["test"])}
        t = report["test"]
        m, p = t["model"], t["persistence"]
        log(f"+{h}h test: MAE {m['mae']:.1f} vs persistence {p['mae']:.1f}, "
            f"category {m['category_acc']:.0%}, band {t['band_coverage']:.0%}")  # fmt: skip
        b.report[str(h)] = report
        n = int(rounds * 1.1)  # a little more data, a few more trees
        b.models[h] = {
            "point": fit(X, n, {}),
            "lo": fit(X, n, quantile(QUANTILES["lo"])),
            "hi": fit(X, n, quantile(QUANTILES["hi"])),
        }
        b.report[str(h)]["importance"] = dict(
            sorted(
                zip(F.FEATURES, b.models[h]["point"].feature_importance("gain").round(0).tolist(),
                    strict=True),
                key=lambda kv: -kv[1],
            )[:15]
        )  # fmt: skip
    return b


# ---------- report ----------


def _fmt(v, pct: bool = False) -> str:
    if v is None:
        return "–"
    return f"{v:.0%}" if pct else f"{v:.1f}"


def report_markdown(b: Bundle, live_mae: dict[int, float] | None = None) -> str:
    """The evaluation report, as Markdown (job summary, release asset, README)."""
    lines = [
        f"# Forecast model {b.version}",
        "",
        f"Data {b.train_start} to {b.train_end}; held-out test = the last {TEST_DAYS} days "
        f"(validation for early stopping = the {VAL_DAYS} days before). One global LightGBM "
        "model per horizon across all cities.",
        "",
        "| Horizon | Method | MAE | RMSE | Category accuracy | Poor+ hit rate "
        "| Poor+ false alarms |",
        "|---|---|---|---|---|---|---|",
    ]
    for h in F.HORIZONS:
        t = b.report[str(h)]["test"]
        for name, label in [
            ("model", "**LightGBM**"),
            ("persistence", "Persistence"),
            ("same_hour_yesterday", "Same hour yesterday"),
        ]:
            m = t[name]
            lines.append(
                f"| +{h}h | {label} | {_fmt(m['mae'])} | {_fmt(m['rmse'])} "
                f"| {_fmt(m['category_acc'], True)} | {_fmt(m['poor_hit_rate'], True)} "
                f"| {_fmt(m['poor_false_alarm'], True)} |"
            )
    lines.append("")
    lo, hi = QUANTILES["lo"], QUANTILES["hi"]
    for h in F.HORIZONS:
        t = b.report[str(h)]["test"]
        gain = 1 - t["model"]["mae"] / t["persistence"]["mae"]
        lines.append(
            f"- **+{h}h:** MAE {gain:.0%} lower than persistence; the {lo:.0%}–{hi:.0%} band "
            f"contained the actual AQI {t['band_coverage']:.0%} of the time "
            f"(nominal {hi - lo:.0%}); {t['model']['n']:,} test forecasts."
        )
    if live_mae:
        lines.append(
            "- Live model on the same test window: "
            + ", ".join(f"+{h}h MAE {v:.1f}" for h, v in live_mae.items())
        )
    per = pd.DataFrame(b.report["24"]["test"]["per_city"])
    if len(per):
        per = per[per["n"] >= 50]
        worse = per[per["mae"] > per["persistence_mae"]]
        lines += [
            "",
            "## Per city (+24h)",
            "",
            f"{len(per)} cities with 50+ test forecasts. The model beats persistence in "
            f"{len(per) - len(worse)} of them. Median city MAE {per['mae'].median():.1f}.",
            "",
            "Hardest cities (highest MAE):",
            "",
            "| City | Test forecasts | MAE | Persistence MAE | Category accuracy |",
            "|---|---|---|---|---|",
        ]
        for r in per.sort_values("mae", ascending=False).head(10).itertuples():
            lines.append(
                f"| {r.slug} | {r.n} | {r.mae:.1f} | {r.persistence_mae:.1f} "
                f"| {r.category_acc:.0%} |"
            )
    imp = b.report["24"].get("importance", {})
    if imp:
        total = sum(imp.values()) or 1
        lines += ["", "## Top features (+24h, share of gain)", ""]
        lines += [f"- {k}: {v / total:.0%}" for k, v in list(imp.items())[:10]]
    return "\n".join(lines) + "\n"
