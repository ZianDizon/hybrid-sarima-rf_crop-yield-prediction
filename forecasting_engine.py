"""Training and inference components for the quarterly hybrid yield model."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestRegressor
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score
from statsmodels.tsa.statespace.sarimax import SARIMAX

CROP_CONFIGS = {
    "Cassava, fresh tubers": {
        "sarima_order": (0, 0, 1),
        "seasonal_order": (0, 1, 1, 4),
        "use_log": False,
        "features": [
            "RAINFALL", "TMAX", "TMIN", "RH", "GDD",
            "HEAT_STRESS_DAYS", "SOIL_MOISTURE", "ET0", "SOLAR_RADIATION",
            "RAIN_LAG1", "RAIN_ROLL2", "TEMP_RANGE", "Q_num",
        ],
        "rf_params": {
            "n_estimators": 300,
            "max_depth": 4,
            "min_samples_leaf": 2,
            "max_features": 0.7,
        },
    },
    "Banana [Saba]": {
        "sarima_order": (0, 1, 1),
        "seasonal_order": (0, 1, 1, 4),
        "use_log": True,
        "features": [
            "RAIN_ANOM", "TMAX_ANOM", "RH_ANOM", "GDD",
            "HEAT_STRESS_DAYS", "SOIL_MOISTURE", "ET0", "SOLAR_RADIATION",
            "TEMP_RANGE", "RAIN_LAG1", "RH_LAG1", "Q_num",
        ],
        "rf_params": {
            "n_estimators": 150,
            "max_depth": 3,
            "min_samples_leaf": 2,
            "max_features": "sqrt",
        },
    },
    "Camote [Sweet potato]": {
        "sarima_order": (1, 0, 0),
        "seasonal_order": (0, 1, 0, 4),
        "use_log": False,
        "features": [
            "TMAX_ANOM", "TMIN_ANOM", "RH_ANOM", "GDD",
            "HEAT_STRESS_DAYS", "SOIL_MOISTURE", "ET0", "SOLAR_RADIATION",
            "Q_num",
        ],
        "rf_params": {
            "n_estimators": 100,
            "max_depth": 2,
            "min_samples_leaf": 4,
            "max_features": "sqrt",
        },
    },
}

CROP_ALIASES = {
    "Cassava": "Cassava, fresh tubers",
    "Camote": "Camote [Sweet potato]",
    "Banana": "Banana [Saba]",
    "Saba": "Banana [Saba]",
}

BASE_WEATHER_COLUMNS = [
    "RAINFALL", "TMAX", "TMIN", "TMEAN", "RH", "GDD",
    "HEAT_STRESS_DAYS", "SOIL_MOISTURE", "ET0", "SOLAR_RADIATION",
]


def resolve_crop_name(crop: str) -> str:
    return CROP_ALIASES.get(crop, crop)


def prepare_quarterly_data(csv_path: str | Path) -> pd.DataFrame:
    """Load and validate the user's crop-yield and station-weather CSV."""
    df = pd.read_csv(csv_path)
    required = {
        "Crop", "Year", "Quarter", "Yield_MT_per_Ha", "RAINFALL",
        "TMAX", "TMIN", "TMEAN", "RH",
    }
    missing = required.difference(df.columns)
    if missing:
        raise ValueError(f"Dataset is missing required columns: {', '.join(sorted(missing))}")

    df = df.copy()
    df["Q_num"] = df["Quarter"].astype(str).str.extract(r"([1-4])$")[0].astype(int)
    df["Year"] = pd.to_numeric(df["Year"], errors="raise").astype(int)
    for column in BASE_WEATHER_COLUMNS + ["Yield_MT_per_Ha"]:
        if column not in df:
            df[column] = np.nan
        df[column] = pd.to_numeric(df[column], errors="coerce")

    df = df.sort_values(["Crop", "Year", "Q_num"]).reset_index(drop=True)
    if df.duplicated(["Crop", "Year", "Q_num"]).any():
        raise ValueError("Dataset contains duplicate crop/year/quarter records.")
    if df["Yield_MT_per_Ha"].isna().any() or (df["Yield_MT_per_Ha"] < 0).any():
        raise ValueError("Yield_MT_per_Ha must contain non-negative numeric values.")
    return df


def _quarterly_climatology(df: pd.DataFrame, fit_end_idx: int) -> dict[str, dict[int, float]]:
    train = df.iloc[:fit_end_idx]
    means = train.groupby("Q_num")[BASE_WEATHER_COLUMNS].mean()
    return {
        column: {
            int(quarter): float(value)
            for quarter, value in means[column].dropna().items()
        }
        for column in BASE_WEATHER_COLUMNS
    }


def engineer_crop_features(
    sub: pd.DataFrame, fit_end_idx: int
) -> tuple[pd.DataFrame, dict[str, dict[int, float]]]:
    """Create lag/anomaly features, imputing missing weather from train-only climatology."""
    df_c = sub.sort_values(["Year", "Q_num"]).reset_index(drop=True).copy()
    quarter_days = df_c.apply(
        lambda row: (
            pd.Period(f"{int(row['Year'])}Q{int(row['Q_num'])}").end_time
            - pd.Period(f"{int(row['Year'])}Q{int(row['Q_num'])}").start_time
        ).days + 1,
        axis=1,
    )
    df_c["GDD"] = df_c["GDD"].fillna(
        (df_c["TMEAN"] - 10.0).clip(lower=0.0) * quarter_days
    )
    df_c["HEAT_STRESS_DAYS"] = df_c["HEAT_STRESS_DAYS"].fillna(
        pd.Series(
            np.where(df_c["TMAX"] > 35.0, quarter_days / 2.0, 0.0),
            index=df_c.index,
        )
    )
    for column in ["SOIL_MOISTURE", "ET0", "SOLAR_RADIATION"]:
        df_c[column] = df_c[column].fillna(0.0)
    clim_map = _quarterly_climatology(df_c, fit_end_idx)

    for column in BASE_WEATHER_COLUMNS:
        fallback = df_c["Q_num"].map(clim_map[column])
        df_c[column] = df_c[column].fillna(fallback)
        if df_c[column].isna().any():
            df_c[column] = df_c[column].fillna(df_c.iloc[:fit_end_idx][column].mean())

    df_c["TEMP_RANGE"] = df_c["TMAX"] - df_c["TMIN"]
    df_c["RAIN_LAG1"] = df_c["RAINFALL"].shift(1).fillna(df_c["RAINFALL"])
    df_c["RH_LAG1"] = df_c["RH"].shift(1).fillna(df_c["RH"])
    df_c["RAIN_ROLL2"] = df_c["RAINFALL"].rolling(2, min_periods=1).sum()
    for column in ["RAINFALL", "TMAX", "TMIN", "RH"]:
        df_c[f"{column}_ANOM"] = (
            df_c[column] - df_c["Q_num"].map(clim_map[column])
        )
    df_c["RAIN_ANOM"] = df_c["RAINFALL_ANOM"]
    df_c["TMAX_ANOM"] = df_c["TMAX"] - df_c["Q_num"].map(clim_map["TMAX"])
    df_c["TMIN_ANOM"] = df_c["TMIN"] - df_c["Q_num"].map(clim_map["TMIN"])
    df_c["RH_ANOM"] = df_c["RH"] - df_c["Q_num"].map(clim_map["RH"])
    return df_c, clim_map


def build_inference_row(
    history_df: pd.DataFrame,
    clim_map: dict[str, dict[int, float]],
    target_quarter: int,
    rainfall: float,
    tmax: float,
    tmin: float,
    rh: float,
    weather_features: dict[str, float] | None = None,
) -> pd.DataFrame:
    """Build the inference feature row; omitted daily-derived values use climatology."""
    weather_features = weather_features or {}
    last_row = history_df.iloc[-1]
    row: dict[str, float | int] = {}
    for column in BASE_WEATHER_COLUMNS:
        row[column] = float(weather_features.get(
            column,
            clim_map.get(column, {}).get(target_quarter, float(last_row.get(column, 0.0))),
        ))
    row.update({
        "RAINFALL": float(rainfall),
        "TMAX": float(tmax),
        "TMIN": float(tmin),
        "RH": float(rh),
        "TEMP_RANGE": float(tmax - tmin),
        "RAIN_LAG1": float(last_row["RAINFALL"]),
        "RH_LAG1": float(last_row["RH"]),
        "RAIN_ROLL2": float(last_row["RAINFALL"]) + float(rainfall),
        "Q_num": int(target_quarter),
    })
    for column in ["RAINFALL", "TMAX", "TMIN", "RH"]:
        baseline = clim_map.get(column, {}).get(target_quarter, row[column])
        row[f"{column}_ANOM"] = row[column] - baseline
    row["RAIN_ANOM"] = row["RAINFALL_ANOM"]
    row["TMAX_ANOM"] = row["TMAX"] - clim_map.get("TMAX", {}).get(target_quarter, row["TMAX"])
    row["TMIN_ANOM"] = row["TMIN"] - clim_map.get("TMIN", {}).get(target_quarter, row["TMIN"])
    row["RH_ANOM"] = row["RH"] - clim_map.get("RH", {}).get(target_quarter, row["RH"])
    return pd.DataFrame([row])


def _fit_sarima(values: np.ndarray, cfg: dict[str, Any]):
    return SARIMAX(
        values,
        order=cfg["sarima_order"],
        seasonal_order=cfg["seasonal_order"],
        enforce_stationarity=False,
        enforce_invertibility=False,
    ).fit(disp=False, maxiter=100)


def _to_yield_scale(values: np.ndarray, use_log: bool) -> np.ndarray:
    return np.exp(values) if use_log else values


def _compute_metrics(actual: np.ndarray, predicted: np.ndarray) -> dict[str, float]:
    nonzero = actual != 0
    mape = (
        float(np.mean(np.abs((actual[nonzero] - predicted[nonzero]) / actual[nonzero])) * 100)
        if nonzero.any()
        else float("nan")
    )
    return {
        "rmse": round(float(np.sqrt(mean_squared_error(actual, predicted))), 4),
        "mae": round(float(mean_absolute_error(actual, predicted)), 4),
        "mape": round(mape, 4),
        "r2": round(float(r2_score(actual, predicted)), 4),
    }


def _train_crop(
    raw_sub: pd.DataFrame, cfg: dict[str, Any], split_ratio: float
) -> tuple[dict[str, Any], dict[str, float]]:
    raw_sub = raw_sub.sort_values(["Year", "Q_num"]).reset_index(drop=True)
    if len(raw_sub) < 20:
        raise ValueError(f"At least 20 quarterly records are required; got {len(raw_sub)}.")
    train_size = int(len(raw_sub) * split_ratio)
    train_size = min(max(train_size, 16), len(raw_sub) - 4)
    dev, dev_clim = engineer_crop_features(raw_sub, fit_end_idx=train_size)
    target = dev["Yield_MT_per_Ha"].to_numpy(dtype=float)
    features = dev[cfg["features"]].to_numpy(dtype=float)
    transformed = np.log(np.maximum(target, 1e-8)) if cfg["use_log"] else target

    # Hold out the latest contiguous portion; neither weather nor yield is shuffled.
    eval_model = _fit_sarima(transformed[:train_size], cfg)
    sarima_test_transformed = np.asarray(eval_model.forecast(steps=len(target) - train_size))
    residuals = transformed[:train_size] - np.asarray(eval_model.fittedvalues)
    residual_model = RandomForestRegressor(**cfg["rf_params"], random_state=42)
    residual_model.fit(features[4:train_size], residuals[4:train_size])

    hybrid_test_transformed = (
        sarima_test_transformed
        + residual_model.predict(features[train_size:])
    )
    actual_test = target[train_size:]
    predicted_test = _to_yield_scale(hybrid_test_transformed, cfg["use_log"])
    metrics = _compute_metrics(actual_test, predicted_test)
    metrics["sarima_rmse"] = round(float(np.sqrt(mean_squared_error(
        actual_test, _to_yield_scale(sarima_test_transformed, cfg["use_log"])
    ))), 4)
    metrics["train_quarters"] = train_size
    metrics["test_quarters"] = len(target) - train_size

    full, full_clim = engineer_crop_features(raw_sub, fit_end_idx=len(raw_sub))
    full_target = full["Yield_MT_per_Ha"].to_numpy(dtype=float)
    full_transformed = np.log(np.maximum(full_target, 1e-8)) if cfg["use_log"] else full_target
    production_sarima = _fit_sarima(full_transformed, cfg)
    full_residuals = full_transformed - np.asarray(production_sarima.fittedvalues)
    production_rf = RandomForestRegressor(**cfg["rf_params"], random_state=42)
    production_rf.fit(full[cfg["features"]].to_numpy(dtype=float)[4:], full_residuals[4:])

    artifact = {
        "version": 1,
        "crop": str(raw_sub["Crop"].iloc[0]),
        "config": cfg,
        "history": full,
        "clim_map": full_clim,
        "sarima_model": production_sarima,
        "rf_model": production_rf,
        "metrics": metrics,
    }
    return artifact, metrics


class HybridCropForecaster:
    """Loads pre-trained artifacts for inference; training is explicit and offline."""

    def __init__(
        self,
        csv_path: str | Path = "Rizal_Quarterly_Trio_Data.csv",
        split_ratio: float = 0.75,
        artifact_dir: str | Path = "artifacts",
    ):
        self.csv_path = Path(csv_path)
        self.split_ratio = split_ratio
        self.artifact_dir = Path(artifact_dir)
        self.artifacts: dict[str, dict[str, Any]] = {}
        self.metrics: dict[str, dict[str, float]] = {}

    def fit_all(self, df: pd.DataFrame | None = None) -> None:
        """Fit each crop and retain artifacts in memory (used by the offline trainer)."""
        dataset = prepare_quarterly_data(self.csv_path) if df is None else df.copy()
        self.artifacts.clear()
        self.metrics.clear()
        for crop, cfg in CROP_CONFIGS.items():
            crop_rows = dataset[dataset["Crop"] == crop]
            if crop_rows.empty:
                raise ValueError(f"No training records found for crop: {crop}")
            artifact, metrics = _train_crop(crop_rows, cfg, self.split_ratio)
            self.artifacts[crop] = artifact
            self.metrics[crop] = metrics

    def load_artifacts(self, artifact_dir: str | Path | None = None) -> None:
        """Load trained crop models without reading training data or fitting models."""
        directory = Path(artifact_dir) if artifact_dir is not None else self.artifact_dir
        loaded: dict[str, dict[str, Any]] = {}
        for crop in CROP_CONFIGS:
            path = directory / f"{self._artifact_name(crop)}.joblib"
            if not path.is_file():
                raise FileNotFoundError(f"Trained model artifact not found: {path}")
            artifact = joblib.load(path)
            if artifact.get("crop") != crop or artifact.get("version") != 1:
                raise ValueError(f"Invalid or incompatible model artifact: {path}")
            loaded[crop] = artifact
        self.artifacts = loaded
        self.metrics = {crop: artifact["metrics"] for crop, artifact in loaded.items()}

    @staticmethod
    def _artifact_name(crop: str) -> str:
        return {
            "Cassava, fresh tubers": "cassava",
            "Banana [Saba]": "banana_saba",
            "Camote [Sweet potato]": "camote",
        }[crop]

    def save_artifacts(self, artifact_dir: str | Path | None = None) -> None:
        directory = Path(artifact_dir) if artifact_dir is not None else self.artifact_dir
        directory.mkdir(parents=True, exist_ok=True)
        for crop, artifact in self.artifacts.items():
            joblib.dump(artifact, directory / f"{self._artifact_name(crop)}.joblib", compress=3)

    def predict_next_quarter(
        self,
        crop: str,
        target_quarter: int,
        rainfall: float,
        tmax: float,
        tmin: float,
        rh: float,
        area_ha: float = 1.0,
        weather_features: dict[str, float] | None = None,
    ) -> dict[str, Any]:
        crop_key = resolve_crop_name(crop)
        if crop_key not in self.artifacts:
            raise KeyError(f"No trained model loaded for crop: {crop_key}")
        art = self.artifacts[crop_key]
        cfg = art["config"]
        sarima_raw = float(np.asarray(art["sarima_model"].forecast(steps=1))[0])
        feature_row = build_inference_row(
            art["history"], art["clim_map"], target_quarter,
            rainfall, tmax, tmin, rh, weather_features,
        )
        rf_residual = float(art["rf_model"].predict(
            feature_row[cfg["features"]].to_numpy(dtype=float)
        )[0])
        hybrid_raw = sarima_raw + rf_residual
        sarima_yield = float(_to_yield_scale(np.array([sarima_raw]), cfg["use_log"])[0])
        hybrid_yield = max(
            0.0, float(_to_yield_scale(np.array([hybrid_raw]), cfg["use_log"])[0])
        )
        evaluation_metrics = dict(self.metrics[crop_key])
        evaluation_metrics.update({
            "hybrid_rmse": evaluation_metrics["rmse"],
            "hybrid_mae": evaluation_metrics["mae"],
            "hybrid_mape": evaluation_metrics["mape"],
            "hybrid_r2": evaluation_metrics["r2"],
        })
        return {
            "crop": crop_key,
            "target_quarter": f"Q{target_quarter}",
            "sarima_baseline_yield_mt_ha": round(sarima_yield, 4),
            "rf_climate_adjustment": round(hybrid_yield - sarima_yield, 4),
            "hybrid_forecast_yield_mt_ha": round(hybrid_yield, 4),
            "estimated_total_volume_mt": round(hybrid_yield * area_ha, 4),
            "evaluation_metrics": evaluation_metrics,
        }
