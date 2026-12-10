import numpy as np
import pandas as pd
from statsmodels.tsa.statespace.sarimax import SARIMAX
from sklearn.ensemble import RandomForestRegressor
from sklearn.model_selection import TimeSeriesSplit
from sklearn.metrics import mean_squared_error, mean_absolute_error, r2_score

CROP_CONFIGS = {
    "Cassava, fresh tubers": {
        "sarima_order": (0, 0, 1),
        "seasonal_order": (0, 1, 1, 4),
        "use_log": False,
        "features": [
            "RAINFALL", "TMAX", "TMIN", "RH",
            "RAIN_LAG1", "RAIN_ROLL2", "TEMP_RANGE", "Q_num"
        ],
        "rf_params": {
            "n_estimators": 300,
            "max_depth": 4,
            "min_samples_leaf": 2,
            "max_features": 0.7,
        },
        "resid_mode": "insample",
    },
    "Banana [Saba]": {
        "sarima_order": (0, 1, 1),
        "seasonal_order": (0, 1, 1, 4),
        "use_log": True,
        "features": [
            "RAIN_ANOM", "TMAX_ANOM", "RH_ANOM",
            "TEMP_RANGE", "RAIN_LAG1", "RH_LAG1", "Q_num"
        ],
        "rf_params": {
            "n_estimators": 150,
            "max_depth": 3,
            "min_samples_leaf": 2,
            "max_features": "sqrt",
        },
        "resid_mode": "oof",
    },
    "Camote [Sweet potato]": {
        "sarima_order": (1, 0, 0),
        "seasonal_order": (0, 1, 0, 4),
        "use_log": False,
        "features": ["TMAX_ANOM", "TMIN_ANOM", "RH_ANOM", "Q_num"],
        "rf_params": {
            "n_estimators": 100,
            "max_depth": 2,
            "min_samples_leaf": 4,
            "max_features": "sqrt",
        },
        "resid_mode": "insample",
    },
}

CROP_ALIASES = {
    "Cassava": "Cassava, fresh tubers",
    "Camote": "Camote [Sweet potato]",
    "Banana": "Banana [Saba]",
    "Saba": "Banana [Saba]",
}


def resolve_crop_name(crop: str) -> str:
    return CROP_ALIASES.get(crop, crop)


def engineer_crop_features(sub: pd.DataFrame, fit_end_idx: int) -> tuple[pd.DataFrame, dict]:
    """
    Derives crop-specific weather lags, rolling moisture, thermal range,
    and leak-free quarterly climatology anomalies anchored on `[:fit_end_idx]`.
    """
    df_c = sub.sort_values(["Year", "Q_num"]).reset_index(drop=True).copy()
    df_c["TEMP_RANGE"] = df_c["TMAX"] - df_c["TMIN"]
    df_c["RAIN_LAG1"] = df_c["RAINFALL"].shift(1).bfill()
    df_c["RH_LAG1"] = df_c["RH"].shift(1).bfill()
    df_c["RAIN_ROLL2"] = df_c["RAINFALL"].rolling(2, min_periods=1).sum()

    clim_map = (
        df_c.iloc[:fit_end_idx]
        .groupby("Q_num")[["RAINFALL", "TMAX", "TMIN", "RH"]]
        .mean()
    )
    df_c["RAIN_ANOM"] = df_c["RAINFALL"] - df_c["Q_num"].map(clim_map["RAINFALL"])
    df_c["TMAX_ANOM"] = df_c["TMAX"] - df_c["Q_num"].map(clim_map["TMAX"])
    df_c["TMIN_ANOM"] = df_c["TMIN"] - df_c["Q_num"].map(clim_map["TMIN"])
    df_c["RH_ANOM"] = df_c["RH"] - df_c["Q_num"].map(clim_map["RH"])
    return df_c, clim_map.to_dict()


def build_inference_row(
    history_df: pd.DataFrame,
    clim_map: dict,
    target_quarter: int,
    rainfall: float,
    tmax: float,
    tmin: float,
    rh: float,
) -> pd.DataFrame:
    """Builds a 1-row feature dataframe for live dashboard/API inference."""
    last_row = history_df.iloc[-1]
    return pd.DataFrame([{
        "RAINFALL": rainfall,
        "TMAX": tmax,
        "TMIN": tmin,
        "RH": rh,
        "TEMP_RANGE": tmax - tmin,
        "RAIN_LAG1": float(last_row["RAINFALL"]),
        "RH_LAG1": float(last_row["RH"]),
        "RAIN_ROLL2": float(last_row["RAINFALL"]) + rainfall,
        "RAIN_ANOM": rainfall - clim_map["RAINFALL"][target_quarter],
        "TMAX_ANOM": tmax - clim_map["TMAX"][target_quarter],
        "TMIN_ANOM": tmin - clim_map["TMIN"][target_quarter],
        "RH_ANOM": rh - clim_map["RH"][target_quarter],
        "Q_num": int(target_quarter),
    }])


class HybridCropForecaster:
    def __init__(self, csv_path: str = "Rizal_Quarterly_Trio_Data.csv", split_ratio: float = 0.75):
        self.csv_path = csv_path
        self.split_ratio = split_ratio
        self.artifacts = {}
        self.metrics = {}

    def fit_all(self):
        df = pd.read_csv(self.csv_path)
        df["Q_num"] = df["Quarter"].str.replace("Q", "").astype(int)

        for crop, cfg in CROP_CONFIGS.items():
            raw_sub = df[df["Crop"] == crop].sort_values(["Year", "Q_num"]).reset_index(drop=True)
            tr_n = 44 if len(raw_sub) == 60 else int(len(raw_sub) * self.split_ratio)
            sub, clim_map = engineer_crop_features(raw_sub, fit_end_idx=tr_n)

            y = sub["Yield_MT_per_Ha"].values
            X = sub[cfg["features"]].values
            y_dev, y_te = y[:tr_n], y[tr_n:]
            X_dev, X_te = X[:tr_n], X[tr_n:]

            s_dev = np.log(y_dev) if cfg["use_log"] else y_dev
            s_full = np.log(y) if cfg["use_log"] else y

            # 1. Benchmark on 75/25 chronological split
            m_eval = SARIMAX(
                s_dev,
                order=cfg["sarima_order"],
                seasonal_order=cfg["seasonal_order"],
                enforce_stationarity=False,
                enforce_invertibility=False,
            ).fit(disp=False, maxiter=50)
            raw_fc_te = m_eval.forecast(steps=len(y_te))
            sarima_te = np.exp(raw_fc_te) if cfg["use_log"] else raw_fc_te

            if cfg["resid_mode"] == "oof":
                tscv = TimeSeriesSplit(n_splits=3, test_size=8)
                oof_idx, oof_resid = [], []
                for f_tr, f_val in tscv.split(s_dev):
                    sf = SARIMAX(
                        s_dev[f_tr],
                        order=cfg["sarima_order"],
                        seasonal_order=cfg["seasonal_order"],
                        enforce_stationarity=False,
                        enforce_invertibility=False,
                    ).fit(disp=False, maxiter=50)
                    oof_idx.append(f_val)
                    oof_resid.append(s_dev[f_val] - sf.forecast(steps=len(f_val)))
                oof_idx = np.concatenate(oof_idx)
                oof_resid = np.concatenate(oof_resid)
                rf_eval = RandomForestRegressor(**cfg["rf_params"], random_state=42)
                rf_eval.fit(X_dev[oof_idx], oof_resid)
            else:
                rf_eval = RandomForestRegressor(**cfg["rf_params"], random_state=42)
                rf_eval.fit(X_dev[4:], s_dev[4:] - m_eval.fittedvalues[4:])

            r_te = rf_eval.predict(X_te)
            hybrid_te = np.exp(raw_fc_te + r_te) if cfg["use_log"] else (raw_fc_te + r_te)

            self.metrics[crop] = {
                "sarima_rmse": round(float(np.sqrt(mean_squared_error(y_te, sarima_te))), 4),
                "hybrid_rmse": round(float(np.sqrt(mean_squared_error(y_te, hybrid_te))), 4),
                "hybrid_mae": round(float(mean_absolute_error(y_te, hybrid_te)), 4),
                "hybrid_r2": round(float(r2_score(y_te, hybrid_te)), 4),
            }

            # 2. Fit production artifacts on full 60-quarter history for live forecasting
            sub_full, clim_full = engineer_crop_features(raw_sub, fit_end_idx=len(raw_sub))
            X_full = sub_full[cfg["features"]].values
            m_full = SARIMAX(
                s_full,
                order=cfg["sarima_order"],
                seasonal_order=cfg["seasonal_order"],
                enforce_stationarity=False,
                enforce_invertibility=False,
            ).fit(disp=False, maxiter=50)

            if cfg["resid_mode"] == "oof":
                tscv_full = TimeSeriesSplit(n_splits=4, test_size=8)
                f_idx, f_res = [], []
                for f_tr, f_val in tscv_full.split(s_full):
                    sf = SARIMAX(
                        s_full[f_tr],
                        order=cfg["sarima_order"],
                        seasonal_order=cfg["seasonal_order"],
                        enforce_stationarity=False,
                        enforce_invertibility=False,
                    ).fit(disp=False, maxiter=50)
                    f_idx.append(f_val)
                    f_res.append(s_full[f_val] - sf.forecast(steps=len(f_val)))
                f_idx = np.concatenate(f_idx)
                f_res = np.concatenate(f_res)
                rf_full = RandomForestRegressor(**cfg["rf_params"], random_state=42)
                rf_full.fit(X_full[f_idx], f_res)
            else:
                rf_full = RandomForestRegressor(**cfg["rf_params"], random_state=42)
                rf_full.fit(X_full[4:], s_full[4:] - m_full.fittedvalues[4:])

            self.artifacts[crop] = {
                "config": cfg,
                "history": sub_full,
                "clim_map": clim_full,
                "sarima_model": m_full,
                "rf_model": rf_full,
            }

    def predict_next_quarter(
        self,
        crop: str,
        target_quarter: int,
        rainfall: float,
        tmax: float,
        tmin: float,
        rh: float,
        area_ha: float = 1.0,
    ) -> dict:
        crop_key = resolve_crop_name(crop)
        art = self.artifacts[crop_key]
        cfg = art["config"]

        raw_sarima_next = float(art["sarima_model"].forecast(steps=1)[0])
        sarima_yield = float(np.exp(raw_sarima_next)) if cfg["use_log"] else raw_sarima_next

        inf_row = build_inference_row(
            art["history"], art["clim_map"], target_quarter, rainfall, tmax, tmin, rh
        )
        rf_resid = float(art["rf_model"].predict(inf_row[cfg["features"]].values)[0])

        hybrid_yield = (
            float(np.exp(raw_sarima_next + rf_resid))
            if cfg["use_log"]
            else float(raw_sarima_next + rf_resid)
        )
        hybrid_yield = max(0.0, hybrid_yield)

        return {
            "crop": crop_key,
            "target_quarter": f"Q{target_quarter}",
            "sarima_baseline_yield_mt_ha": round(sarima_yield, 4),
            "rf_climate_adjustment": round(hybrid_yield - sarima_yield, 4),
            "hybrid_forecast_yield_mt_ha": round(hybrid_yield, 4),
            "estimated_total_volume_mt": round(hybrid_yield * area_ha, 4),
            "evaluation_metrics": self.metrics[crop_key],
        }


if __name__ == "__main__":
    engine = HybridCropForecaster("Rizal_Quarterly_Trio_Data.csv")
    engine.fit_all()
    print("Evaluation Metrics:", engine.metrics)