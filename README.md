# Rizal Crop Yield Decision-Support System

Quarterly crop-yield forecasts for Cassava, Banana (Saba), and Camote use a
SARIMA forecast plus a Random Forest weather-residual adjustment. The repository
contains a FastAPI inference service, a React dashboard, and a separate offline
training script.

## Data and training

`Rizal_Quarterly_Trio_Data.csv` is the ground-truth source for yield and
quarterly station weather. It currently has 60 quarters per crop (2010–2024);
there is no daily station-log file. `train_models.py` enriches the history with
Open-Meteo ERA5 daily aggregates at PAGASA Tanay, Rizal (14.5814, 121.3693).
Locally recorded quarterly values take precedence; ERA5 fills missing quarterly
weather and supplies daily-derived features such as GDD, heat-stress days, soil
moisture, ET₀, and solar radiation.

Train locally and export deployment artifacts:

```powershell
.\.venv\Scripts\python.exe train_models.py
```

The script writes crop model `.joblib` files, `quarterly_summary.csv`, and
`training_metrics.json` into the repository-root `artifacts\` directory. The
directory is intentionally not ignored by Git because the serving deployment
needs the serialized files. Use `--offline` to skip the Open-Meteo request;
missing daily-derived features are then estimated or represented by zero
sentinels as appropriate. The script prints chronological 75/25 holdout RMSE,
MAE, and MAPE for each crop.

## Run the application

Start the backend from the repository root:

```powershell
.\.venv\Scripts\python.exe -m uvicorn main:app --host 0.0.0.0 --port 8000
```

The server loads only the prebuilt files in `artifacts\` and does not train or
write models at startup. Set `OPENWEATHERMAP_API_KEY` in the server environment
to enable blending with OpenWeatherMap's free 5-day/3-hour forecast. Open-Meteo
provides the 14-day forecast and seasonal forecast. API responses are cached in
memory for four hours. If providers fail, the service uses the bundled
`data\demo_weather.json` and reports that it is in demo mode.

Run the dashboard:

```powershell
cd dss-dashboard
npm run dev
```

Set `VITE_API_BASE` at dashboard build time if the API is hosted somewhere other
than `http://localhost:8000`.

The dashboard defaults to live weather, model-based crop ranking, and
recommendations. **What-If Scenario** keeps manual weather inputs available for
testing extreme conditions without changing the live outlook.

## Evaluation and data caveat

The holdout is the most recent 15 quarters for each crop, with the preceding 45
quarters used for model fitting. No rows are randomly split. The weather source
CSV contains quarterly aggregates rather than daily station logs; therefore,
elapsed-quarter weather is labeled as Open-Meteo recent history, not station
observations. The dashboard/API expose source notes and distinguish the demo
fallback from live or partial weather data.
