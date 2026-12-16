"""Offline training and artifact export for the crop-yield inference service."""

from __future__ import annotations

import argparse
import json
import warnings
from datetime import date
from pathlib import Path
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import urlopen

import numpy as np
import pandas as pd

from forecasting_engine import BASE_WEATHER_COLUMNS, HybridCropForecaster, prepare_quarterly_data

ROOT = Path(__file__).resolve().parent
DEFAULT_DATA = ROOT / "Rizal_Quarterly_Trio_Data.csv"
DEFAULT_ARTIFACTS = ROOT / "artifacts"
STATION_LATITUDE = 14.5814
STATION_LONGITUDE = 121.3693
OPEN_METEO_ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"

DAILY_VARIABLES = [
    "temperature_2m_max",
    "temperature_2m_min",
    "temperature_2m_mean",
    "precipitation_sum",
    "relative_humidity_2m_mean",
    "soil_moisture_0_to_7cm_mean",
    "et0_fao_evapotranspiration",
    "shortwave_radiation_sum",
]


def fetch_open_meteo_history(start: date, end: date) -> pd.DataFrame:
    params = {
        "latitude": STATION_LATITUDE,
        "longitude": STATION_LONGITUDE,
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
        "daily": ",".join(DAILY_VARIABLES),
        "timezone": "Asia/Manila",
        "models": "era5",
    }
    request_url = f"{OPEN_METEO_ARCHIVE_URL}?{urlencode(params)}"
    with urlopen(request_url, timeout=60) as response:
        payload = json.load(response)
    if "daily" not in payload or "time" not in payload["daily"]:
        raise ValueError("Open-Meteo response did not contain daily historical weather.")
    return pd.DataFrame(payload["daily"])


def aggregate_daily_weather(daily: pd.DataFrame) -> pd.DataFrame:
    """Convert Open-Meteo daily ERA5 values into quarterly agronomic summaries."""
    data = daily.copy()
    data["date"] = pd.to_datetime(data["time"], errors="raise")
    data["Year"] = data["date"].dt.year
    data["Q_num"] = data["date"].dt.quarter
    data["GDD_daily"] = (pd.to_numeric(
        data["temperature_2m_mean"], errors="coerce"
    ) - 10.0).clip(lower=0.0)
    data["HEAT_STRESS_DAYS_daily"] = (
        pd.to_numeric(data["temperature_2m_max"], errors="coerce") > 35.0
    ).astype(float)

    grouped = data.groupby(["Year", "Q_num"], as_index=False).agg(
        ERA5_RAINFALL=("precipitation_sum", "sum"),
        ERA5_TMAX=("temperature_2m_max", "max"),
        ERA5_TMIN=("temperature_2m_min", "min"),
        ERA5_TMEAN=("temperature_2m_mean", "mean"),
        ERA5_RH=("relative_humidity_2m_mean", "mean"),
        GDD=("GDD_daily", "sum"),
        HEAT_STRESS_DAYS=("HEAT_STRESS_DAYS_daily", "sum"),
        SOIL_MOISTURE=("soil_moisture_0_to_7cm_mean", "mean"),
        ET0=("et0_fao_evapotranspiration", "sum"),
        SOLAR_RADIATION=("shortwave_radiation_sum", "sum"),
    )
    return grouped


def merge_weather_history(
    quarterly: pd.DataFrame, era5_quarterly: pd.DataFrame
) -> pd.DataFrame:
    """Retain local station aggregates, filling their gaps with ERA5 values."""
    joined = quarterly.merge(
        era5_quarterly, on=["Year", "Q_num"], how="left", suffixes=("_local", "_era5")
    )
    for local, era5 in [
        ("RAINFALL", "ERA5_RAINFALL"),
        ("TMAX", "ERA5_TMAX"),
        ("TMIN", "ERA5_TMIN"),
        ("TMEAN", "ERA5_TMEAN"),
        ("RH", "ERA5_RH"),
    ]:
        joined[local] = joined[local].fillna(joined[era5])

    for column in ["GDD", "HEAT_STRESS_DAYS", "SOIL_MOISTURE", "ET0", "SOLAR_RADIATION"]:
        local_column = f"{column}_local"
        era5_column = f"{column}_era5"
        if local_column in joined:
            joined[column] = joined[local_column].fillna(joined.get(era5_column))
            joined = joined.drop(columns=[local_column])
        elif era5_column in joined:
            joined[column] = joined[era5_column]
        if era5_column in joined:
            joined = joined.drop(columns=[era5_column])

    for column in BASE_WEATHER_COLUMNS:
        if column not in joined:
            joined[column] = np.nan
    return joined.drop(columns=[c for c in joined.columns if c.startswith("ERA5_")])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=DEFAULT_DATA)
    parser.add_argument("--artifact-dir", type=Path, default=DEFAULT_ARTIFACTS)
    parser.add_argument("--split-ratio", type=float, default=0.75)
    parser.add_argument(
        "--offline",
        action="store_true",
        help="Skip the Open-Meteo historical API and train from local quarterly records only.",
    )
    args = parser.parse_args()
    if not 0.6 <= args.split_ratio <= 0.9:
        parser.error("--split-ratio must be between 0.6 and 0.9.")

    dataset = prepare_quarterly_data(args.data)
    weather_source = "local quarterly station aggregates"
    if not args.offline:
        first_date = date(int(dataset["Year"].min()), 1, 1)
        last_date = date(int(dataset["Year"].max()), 12, 31)
        try:
            daily = fetch_open_meteo_history(first_date, last_date)
            dataset = merge_weather_history(dataset, aggregate_daily_weather(daily))
            weather_source = "local quarterly station aggregates + Open-Meteo ERA5 daily history"
        except (OSError, URLError, TimeoutError, ValueError, KeyError) as exc:
            warnings.warn(
                f"Open-Meteo historical data unavailable ({exc}); using local CSV weather "
                "and train-only climatology for daily-derived features.",
                RuntimeWarning,
            )

    forecaster = HybridCropForecaster(
        csv_path=args.data,
        split_ratio=args.split_ratio,
        artifact_dir=args.artifact_dir,
    )
    forecaster.fit_all(dataset)
    forecaster.save_artifacts()

    args.artifact_dir.mkdir(parents=True, exist_ok=True)
    summary = pd.concat(
        [artifact["history"] for artifact in forecaster.artifacts.values()],
        ignore_index=True,
    )
    summary_columns = [
        "Crop", "Year", "Quarter", "Q_num", "Volume_MT", "Area_Ha",
        "Yield_MT_per_Ha", *BASE_WEATHER_COLUMNS,
    ]
    summary_columns = [column for column in summary_columns if column in summary.columns]
    summary[summary_columns].to_csv(args.artifact_dir / "quarterly_summary.csv", index=False)
    metadata = {
        "source_csv": args.data.name,
        "weather_source": weather_source,
        "station": {
            "name": "PAGASA Tanay, Rizal",
            "latitude": STATION_LATITUDE,
            "longitude": STATION_LONGITUDE,
        },
        "split_protocol": "chronological holdout; most recent 25% of quarters per crop",
        "metrics": forecaster.metrics,
    }
    (args.artifact_dir / "training_metrics.json").write_text(
        json.dumps(metadata, indent=2), encoding="utf-8"
    )

    print(f"Weather source: {weather_source}")
    print(f"Artifacts written to: {args.artifact_dir.resolve()}")
    print("Chronological holdout metrics (yield in MT/ha; MAPE in %):")
    print(f"{'Crop':32} {'RMSE':>10} {'MAE':>10} {'MAPE':>10}")
    for crop, metrics in forecaster.metrics.items():
        print(
            f"{crop:32} {metrics['rmse']:>10.4f} "
            f"{metrics['mae']:>10.4f} {metrics['mape']:>9.2f}%"
        )


if __name__ == "__main__":
    main()
