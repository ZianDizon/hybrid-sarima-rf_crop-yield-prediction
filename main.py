from fastapi import FastAPI, HTTPException, UploadFile, File
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
import shutil
import os

from forecasting_engine import HybridCropForecaster, resolve_crop_name

DATA_PATH = "Rizal_Quarterly_Trio_Data.csv"

app = FastAPI(
    title="Rizal Hybrid SARIMA-RF Crop Yield Forecasting API",
    version="2.0.0",
    description="Quarterly yield forecasting & DA-ACAP agronomic recommendation service for Cassava, Camote, and Banana (Saba).",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

engine = HybridCropForecaster(csv_path=DATA_PATH, split_ratio=0.75)


@app.on_event("startup")
def startup_event():
    if not os.path.exists(DATA_PATH):
        raise RuntimeError(f"Master dataset not found at {DATA_PATH}")
    engine.fit_all()


class ForecastRequest(BaseModel):
    crop: str = Field(..., example="Banana [Saba]")
    target_quarter: int = Field(..., ge=1, le=4, example=1)
    rainfall: float = Field(..., ge=0.0, example=210.0)
    tmax: float = Field(..., example=32.5)
    tmin: float = Field(..., example=19.2)
    rh: float = Field(..., ge=0.0, le=100.0, example=82.0)
    area_ha: float = Field(1.0, gt=0.0, example=10.0)


def generate_da_acap_recommendations(crop_key: str, req: ForecastRequest, clim_map: dict) -> list[dict]:
    """Rule-based agronomic interventions aligned with DA-ACAP CALABARZON thresholds."""
    q = req.target_quarter
    rain_norm = clim_map["RAINFALL"][q]
    tmax_norm = clim_map["TMAX"][q]
    rh_norm = clim_map["RH"][q]

    rain_ratio = req.rainfall / rain_norm if rain_norm > 0 else 1.0
    tmax_diff = req.tmax - tmax_norm
    rh_diff = req.rh - rh_norm

    recs = []

    if rain_ratio >= 1.25:
        if "Cassava" in crop_key or "Camote" in crop_key:
            recs.append({
                "severity": "High",
                "trigger": f"Above-Normal Rainfall ({req.rainfall:.1f} mm vs. {rain_norm:.1f} mm Q{q} normal)",
                "action": "Deepen perimeter drainage canals and elevate planting ridges to prevent tuber waterlogging and root rot.",
            })
        else:
            recs.append({
                "severity": "High",
                "trigger": f"Above-Normal Rainfall ({req.rainfall:.1f} mm vs. {rain_norm:.1f} mm Q{q} normal)",
                "action": "Clear field drainage channels, prop fruiting Banana (Saba) pseudostems against wind/soil softening, and monitor for Black Sigatoka.",
            })
    elif rain_ratio <= 0.75:
        recs.append({
            "severity": "Moderate" if "Camote" in crop_key else "High",
            "trigger": f"Below-Normal Rainfall / Dry Spell ({req.rainfall:.1f} mm vs. {rain_norm:.1f} mm Q{q} normal)",
            "action": "Apply organic crop residue mulching to conserve soil moisture and schedule supplemental irrigation during early root/bunch development.",
        })

    if tmax_diff >= 1.0:
        recs.append({
            "severity": "Moderate",
            "trigger": f"Elevated Maximum Temperature ({req.tmax:.1f}°C vs. {tmax_norm:.1f}°C Q{q} normal)",
            "action": "Shift transplanting/fertilizer top-dressing to early morning or late afternoon to minimize osmotic and heat stress.",
        })

    if rh_diff >= 4.0 or req.rh >= 86.0:
        recs.append({
            "severity": "Moderate",
            "trigger": f"High Relative Humidity ({req.rh:.1f}% vs. {rh_norm:.1f}% Q{q} normal)",
            "action": "Prune dense canopy foliage to improve airflow and inspect leaves early for fungal blight or leaf spot outbreaks.",
        })

    if not recs:
        recs.append({
            "severity": "Normal",
            "trigger": f"Near-Normal Q{q} Agro-Climatic Conditions",
            "action": "Maintain standard DA-ACAP fertilization, weeding, and quarterly harvest scheduling.",
        })

    return recs


@app.get("/health")
def health_check():
    return {"status": "ok", "crops_loaded": list(engine.artifacts.keys())}


@app.get("/metrics")
def get_model_metrics():
    per_crop = engine.metrics
    avg_r2 = round(sum(m["hybrid_r2"] for m in per_crop.values()) / len(per_crop), 4)
    avg_rmse = round(sum(m["hybrid_rmse"] for m in per_crop.values()) / len(per_crop), 4)
    avg_mae = round(sum(m["hybrid_mae"] for m in per_crop.values()) / len(per_crop), 4)
    return {
        "split_protocol": "75/25 Chronological Split (44 Train/Val | 16 Test Quarters)",
        "per_crop": per_crop,
        "global_average": {
            "hybrid_r2": avg_r2,
            "hybrid_rmse": avg_rmse,
            "hybrid_mae": avg_mae,
        },
    }


@app.get("/history/{crop}")
def get_crop_history(crop: str):
    crop_key = resolve_crop_name(crop)
    if crop_key not in engine.artifacts:
        raise HTTPException(status_code=404, detail=f"Unsupported crop: {crop}")
    hist_df = engine.artifacts[crop_key]["history"]
    cols = ["Year", "Quarter", "Volume_MT", "Area_Ha", "Yield_MT_per_Ha", "RAINFALL", "TMAX", "TMIN", "RH"]
    return {"crop": crop_key, "records": hist_df[cols].to_dict(orient="records")}


@app.post("/predict")
def predict_yield(req: ForecastRequest):
    crop_key = resolve_crop_name(req.crop)
    if crop_key not in engine.artifacts:
        raise HTTPException(status_code=400, detail=f"Unsupported crop: {req.crop}")

    result = engine.predict_next_quarter(
        crop=crop_key,
        target_quarter=req.target_quarter,
        rainfall=req.rainfall,
        tmax=req.tmax,
        tmin=req.tmin,
        rh=req.rh,
        area_ha=req.area_ha,
    )
    clim_map = engine.artifacts[crop_key]["clim_map"]
    result["recommendations"] = generate_da_acap_recommendations(crop_key, req, clim_map)
    return result


@app.post("/retrain")
def retrain_models(file: UploadFile = File(None)):
    """Re-fits all crop SARIMA-RF models (optionally replacing the master CSV first)."""
    if file is not None:
        if not file.filename.endswith(".csv"):
            raise HTTPException(status_code=400, detail="Uploaded file must be a .csv file.")
        with open(DATA_PATH, "wb") as buffer:
            shutil.copyfileobj(file.file, buffer)
    engine.fit_all()
    return {
        "message": "Hybrid SARIMA-RF models retrained successfully.",
        "metrics": engine.metrics,
    }