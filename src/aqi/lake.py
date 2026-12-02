"""Full history as Parquet: a local folder, stored on GitHub as release assets.

Local layout:
    city_hourly/year=YYYY/month=MM/part-0.parquet   one row per city and hour
    city_daily/year=YYYY/part-0.parquet             one row per city and day
Rows carry `slug` (stable across databases) instead of the database city_id.

On GitHub the files live as assets of one release (tag `data`) on this repo.
Release assets can't have folders, so each path is flattened into the asset
name, e.g. city_hourly/year=2026/month=11/part-0.parquet <-> city_hourly.2026-11.parquet.
Uploading and downloading use the `gh` CLI with the job's GITHUB_TOKEN.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pandas as pd

LOCAL = Path("data/lake")
RELEASE_TAG = "data"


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


def asset_name(path: Path, root: Path = LOCAL) -> str:
    """Flatten a lake path into a release asset name."""
    rel = path.relative_to(root).as_posix()
    m = re.fullmatch(r"(\w+)/year=(\d{4})/month=(\d{2})/part-0\.parquet", rel)
    if m:
        return f"{m[1]}.{m[2]}-{m[3]}.parquet"
    m = re.fullmatch(r"(\w+)/year=(\d{4})/part-0\.parquet", rel)
    if m:
        return f"{m[1]}.{m[2]}.parquet"
    raise ValueError(f"not a lake file: {rel}")


def lake_path(name: str, root: Path = LOCAL) -> Path:
    """Inverse of asset_name."""
    m = re.fullmatch(r"(\w+)\.(\d{4})-(\d{2})\.parquet", name)
    if m:
        return root / m[1] / f"year={m[2]}" / f"month={m[3]}" / "part-0.parquet"
    m = re.fullmatch(r"(\w+)\.(\d{4})\.parquet", name)
    if m:
        return root / m[1] / f"year={m[2]}" / "part-0.parquet"
    raise ValueError(f"not a lake asset: {name}")


def _gh(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["gh", *args], check=check, capture_output=True, text=True)


def upload(tag: str, paths: list[Path], title: str, notes: str) -> int:
    """Upload files as assets of release `tag` (created if missing), replacing same names."""
    if not paths:
        return 0
    if _gh("release", "view", tag, check=False).returncode != 0:
        _gh("release", "create", tag, "--title", title, "--notes", notes, "--latest=false")
    names = [str(p) for p in paths]
    for i in range(0, len(names), 50):
        _gh("release", "upload", tag, *names[i : i + 50], "--clobber")
    return len(names)


def download(tag: str, pattern: str, dest: Path) -> list[Path]:
    """Download release assets matching `pattern` into `dest`. [] if there's no release."""
    dest.mkdir(parents=True, exist_ok=True)
    res = _gh(
        "release", "download", tag, "--pattern", pattern, "--dir", str(dest), "--clobber",
        check=False,
    )  # fmt: skip
    if res.returncode != 0:
        return []
    return sorted(dest.glob(pattern))


def publish(root: Path = LOCAL, files: list[Path] | None = None) -> int:
    """Upload lake files to the `data` release (created if missing). Returns files sent."""
    files = files or sorted(root.glob("*/year=*/**/part-0.parquet"))
    if not files:
        return 0
    staging = root.parent / "_release_upload"
    staging.mkdir(parents=True, exist_ok=True)
    named = []
    for f in files:
        target = staging / asset_name(f, root)
        target.write_bytes(f.read_bytes())
        named.append(target)
    n = upload(
        RELEASE_TAG, named, "Data: city air quality history",
        "Hourly and daily city AQI history as Parquet. Updated by the jobs.",
    )  # fmt: skip
    for p in named:
        p.unlink()
    return n


def fetch(root: Path = LOCAL, pattern: str = "*.parquet") -> int:
    """Download the release's lake files into the local folder. Returns files fetched."""
    n = 0
    for f in download(RELEASE_TAG, pattern, root.parent / "_release_download"):
        dest = lake_path(f.name, root)
        dest.parent.mkdir(parents=True, exist_ok=True)
        f.replace(dest)
        n += 1
    return n
