from pathlib import Path
from typing import Any
import os

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from agronomic_rules import generate_recommendations, quarter_climatology
from forecasting_engine import (
    BASE_WEATHER_COLUMNS,
    CROP_CONFIGS,
    HybridCropForecaster,
    resolve_crop_name,
)
from weather_service import WeatherOutlookService

ROOT = Path(__file__).resolve().parent
ARTIFACT_DIR = ROOT / "artifacts"
SUMMARY_PATH = ARTIFACT_DIR / "quarterly_summary.csv"

app = FastAPI(
    title="Rizal Hybrid SARIMA-RF Crop Yield Decision Support API",
    version="3.0.0",
    description=(
        "Quarterly crop-yield forecasts, weather outlooks, crop rankings, and "
        "explainable agronomic recommendations."
    ),
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

engine = HybridCropForecaster(artifact_dir=ARTIFACT_DIR)
weather_service = WeatherOutlookService(summary_path=SUMMARY_PATH, demo_path=ROOT / "data" / "demo_weather.json")


@app.on_event("startup")
def startup_event() -> None:
    engine.load_artifacts()


class ForecastRequest(BaseModel):
    crop: str = Field(..., example="Banana [Saba]")
    target_quarter: int = Field(..., ge=1, le=4, example=1)
    rainfall: float = Field(..., ge=0.0, example=210.0)
    tmax: float = Field(..., example=32.5)
    tmin: float = Field(..., example=19.2)
    rh: float = Field(..., ge=0.0, le=100.0, example=82.0)
    area_ha: float = Field(1.0, gt=0.0, example=10.0)
    gdd: float | None = Field(None, ge=0.0)
    heat_stress_days: float | None = Field(None, ge=0.0)
    soil_moisture: float | None = Field(None, ge=0.0, le=1.0)
    et0: float | None = Field(None, ge=0.0)
    solar_radiation: float | None = Field(None, ge=0.0)


def _forecast_crops(
    target_quarter: int,
    weather: dict[str, float],
    area_ha: float,
) -> list[dict[str, Any]]:
    ranked: list[dict[str, Any]] = []
    for crop in CROP_CONFIGS:
        crop_weather = dict(weather)
        climatology = quarter_climatology(engine, crop, target_quarter)
        for column in ["GDD", "HEAT_STRESS_DAYS", "SOIL_MOISTURE", "ET0", "SOLAR_RADIATION"]:
            crop_weather.setdefault(column, climatology.get(column, 0.0))
        prediction = engine.predict_next_quarter(
            crop=crop,
            target_quarter=target_quarter,
            rainfall=crop_weather["RAINFALL"],
            tmax=crop_weather["TMAX"],
            tmin=crop_weather["TMIN"],
            rh=crop_weather["RH"],
            area_ha=area_ha,
            weather_features=crop_weather,
        )
        history = engine.artifacts[crop]["history"]
        baseline = float(history["Yield_MT_per_Ha"].mean())
        relative = prediction["hybrid_forecast_yield_mt_ha"] / baseline * 100 if baseline > 0 else 0
        prediction["baseline_yield_mt_ha"] = round(baseline, 4)
        prediction["health_score"] = round(max(0.0, relative), 1)
        prediction["projected_weather_features"] = crop_weather
        prediction["recommendations"] = generate_recommendations(
            crop, crop_weather, climatology
        )
        ranked.append(prediction)
    return sorted(ranked, key=lambda item: item["health_score"], reverse=True)


def _scenario_features(req: ForecastRequest) -> dict[str, float]:
    feature_overrides = {
        "GDD": req.gdd,
        "HEAT_STRESS_DAYS": req.heat_stress_days,
        "SOIL_MOISTURE": req.soil_moisture,
        "ET0": req.et0,
        "SOLAR_RADIATION": req.solar_radiation,
    }
    return {
        "RAINFALL": req.rainfall,
        "TMAX": req.tmax,
        "TMIN": req.tmin,
        "TMEAN": (req.tmax + req.tmin) / 2,
        "RH": req.rh,
        **{
            key: float(value) for key, value in feature_overrides.items()
            if value is not None
        },
    }


@app.get("/health")
def health_check() -> dict[str, Any]:
    return {
        "status": "ok" if engine.artifacts else "models_not_loaded",
        "crops_loaded": list(engine.artifacts),
        "artifact_directory": str(ARTIFACT_DIR),
        "openweathermap_configured": bool(os.getenv("OPENWEATHERMAP_API_KEY")),
    }


@app.get("/metrics")
def get_model_metrics() -> dict[str, Any]:
    if not engine.metrics:
        raise HTTPException(status_code=503, detail="Model artifacts have not been loaded.")
    metrics = {}
    for crop, values in engine.metrics.items():
        metrics[crop] = {
            **values,
            "hybrid_rmse": values["rmse"],
            "hybrid_mae": values["mae"],
            "hybrid_mape": values["mape"],
            "hybrid_r2": values["r2"],
        }
    return {
        "split_protocol": "75/25 chronological holdout (45 train / 15 test quarters per crop)",
        "per_crop": metrics,
        "global_average": {
            metric: round(sum(row[metric] for row in metrics.values()) / len(metrics), 4)
            for metric in ["hybrid_rmse", "hybrid_mae", "hybrid_mape", "hybrid_r2"]
        },
    }


@app.get("/history/{crop}")
def get_crop_history(crop: str) -> dict[str, Any]:
    crop_key = resolve_crop_name(crop)
    if crop_key not in engine.artifacts:
        raise HTTPException(status_code=404, detail=f"Unsupported crop: {crop}")
    history = engine.artifacts[crop_key]["history"]
    requested = [
        "Year", "Quarter", "Volume_MT", "Area_Ha", "Yield_MT_per_Ha",
        *BASE_WEATHER_COLUMNS,
    ]
    columns = [column for column in requested if column in history.columns]
    return {"crop": crop_key, "records": history[columns].to_dict(orient="records")}


@app.get("/forecast")
def get_forecast(
    target_quarter: int = Query(1, ge=1, le=4),
    area_ha: float = Query(1.0, gt=0.0),
):
    outlook = weather_service.get_outlook(target_quarter)
    ranked = _forecast_crops(target_quarter, outlook["weather_features"], area_ha)
    for item in ranked:
        item["relative_yield_percent"] = item["health_score"]
    return {
        "outlook": outlook,
        "ranked_crops": ranked,
        "recommendations": ranked[0]["recommendations"] if ranked else [],
    }


@app.post("/scenario")
def run_scenario(req: ForecastRequest) -> dict[str, Any]:
    selected_crop = resolve_crop_name(req.crop)
    if selected_crop not in engine.artifacts:
        raise HTTPException(status_code=400, detail=f"Unsupported crop: {req.crop}")
    features = _scenario_features(req)
    ranked = _forecast_crops(req.target_quarter, features, req.area_ha)
    selected = next(item for item in ranked if item["crop"] == selected_crop)
    return {
        "mode": "what_if_scenario",
        "is_demo": False,
        "target_quarter": f"Q{req.target_quarter}",
        "weather_features": features,
        "selected_forecast": selected,
        "ranked_crops": ranked,
        "recommendations": selected["recommendations"],
    }


@app.post("/predict")
def predict_yield(req: ForecastRequest) -> dict[str, Any]:
    crop_key = resolve_crop_name(req.crop)
    if crop_key not in engine.artifacts:
        raise HTTPException(status_code=400, detail=f"Unsupported crop: {req.crop}")
    features = _scenario_features(req)
    result = engine.predict_next_quarter(
        crop=crop_key,
        target_quarter=req.target_quarter,
        rainfall=req.rainfall,
        tmax=req.tmax,
        tmin=req.tmin,
        rh=req.rh,
        area_ha=req.area_ha,
        weather_features=features,
    )
    result["recommendations"] = generate_recommendations(
        crop_key, features, quarter_climatology(engine, crop_key, req.target_quarter)
    )
    return result
