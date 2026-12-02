"""Full history as Parquet: local folder, mirrored to a Hugging Face dataset repo.

Layout (same locally and on Hugging Face):
    city_hourly/year=YYYY/month=MM/part-0.parquet   one row per city and hour
    city_daily/year=YYYY/part-0.parquet             one row per city and day
Rows carry `slug` (stable across databases) instead of the database city_id.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd

from aqi.config import settings

LOCAL = Path("data/lake")


def write_city_hourly(df: pd.DataFrame, root: Path = LOCAL) -> list[Path]:
    """Write/merge monthly files. Existing rows for the same (slug, ts) are replaced."""
    paths = []
    ts = pd.to_datetime(df["ts"], utc=True)
    for (y, m), part in df.groupby([ts.dt.year, ts.dt.month]):
        path = root / "city_hourly" / f"year={y}" / f"month={m:02d}" / "part-0.parquet"
        paths.append(_merge_write(path, part, keys=["slug", "ts"]))
    return paths


def write_city_daily(df: pd.DataFrame, root: Path = LOCAL) -> list[Path]:
    paths = []
    days = pd.to_datetime(df["day"])
    for y, part in df.groupby(days.dt.year):
        path = root / "city_daily" / f"year={y}" / "part-0.parquet"
        paths.append(_merge_write(path, part, keys=["slug", "day"]))
    return paths


def _merge_write(path: Path, new: pd.DataFrame, keys: list[str]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        old = pd.read_parquet(path)
        new = pd.concat([old, new], ignore_index=True).drop_duplicates(keys, keep="last")
    new = new.sort_values(keys).reset_index(drop=True)
    new.to_parquet(path, compression="zstd", index=False)
    return path


def read_city_hourly(root: Path = LOCAL) -> pd.DataFrame:
    files = sorted((root / "city_hourly").glob("year=*/month=*/part-0.parquet"))
    if not files:
        return pd.DataFrame()
    return pd.concat([pd.read_parquet(f) for f in files], ignore_index=True)


def upload(root: Path = LOCAL, message: str = "Update city history") -> str | None:
    """Push the local lake to the Hugging Face dataset repo (needs HF_TOKEN)."""
    token = settings().hf_token
    if token is None:
        return None
    from huggingface_hub import HfApi

    api = HfApi(token=token.get_secret_value())
    api.create_repo(settings().hf_repo_id, repo_type="dataset", exist_ok=True)
    info = api.upload_folder(
        repo_id=settings().hf_repo_id,
        repo_type="dataset",
        folder_path=str(root),
        commit_message=message,
    )
    return str(info)
