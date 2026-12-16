import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import URLError

from agronomic_rules import generate_recommendations
from forecasting_engine import HybridCropForecaster, prepare_quarterly_data
from weather_service import WeatherOutlookService

ROOT = Path(__file__).resolve().parents[1]


class TrainingPipelineTests(unittest.TestCase):
    def test_quarterly_data_has_60_chronological_records_per_crop(self):
        data = prepare_quarterly_data(ROOT / "Rizal_Quarterly_Trio_Data.csv")
        counts = data.groupby("Crop").size().to_dict()
        self.assertEqual(set(counts.values()), {60})
        self.assertEqual(data.groupby("Crop")["Year"].min().unique().tolist(), [2010])

    def test_serialized_models_load_and_predict(self):
        engine = HybridCropForecaster(artifact_dir=ROOT / "artifacts")
        engine.load_artifacts()
        self.assertEqual(len(engine.artifacts), 3)
        prediction = engine.predict_next_quarter(
            "Cassava", 1, rainfall=200, tmax=32, tmin=20, rh=80
        )
        self.assertGreaterEqual(prediction["hybrid_forecast_yield_mt_ha"], 0)
        self.assertIn("hybrid_mape", prediction["evaluation_metrics"])
        self.assertEqual(engine.metrics["Cassava, fresh tubers"]["test_quarters"], 15)


class WeatherAndAdviceTests(unittest.TestCase):
    def test_daily_weather_aggregation_has_required_features(self):
        service = WeatherOutlookService(
            summary_path=ROOT / "artifacts" / "quarterly_summary.csv",
            demo_path=ROOT / "data" / "demo_weather.json",
        )
        daily = [
            {"tmax": 36.0, "tmin": 22.0, "tmean": 29.0, "rainfall": 4.0,
             "rh": 80.0, "soil_moisture": 0.3, "et0": 3.0, "solar_radiation": 12.0},
            {"tmax": 33.0, "tmin": 21.0, "tmean": 27.0, "rainfall": 6.0,
             "rh": 84.0, "soil_moisture": 0.4, "et0": 2.0, "solar_radiation": 10.0},
        ]
        features = service._aggregate_features(daily)
        self.assertEqual(features["RAINFALL"], 10.0)
        self.assertEqual(features["HEAT_STRESS_DAYS"], 1.0)
        self.assertEqual(features["GDD"], 36.0)

    def test_cache_hit_avoids_rebuilding_outlook(self):
        service = WeatherOutlookService(cache_ttl_seconds=60)
        result = {"mode": "demo", "is_demo": True}
        with patch.object(service, "_build_outlook", return_value=result) as build:
            first = service.get_outlook(1)
            second = service.get_outlook(1)
        self.assertEqual(first["cache"], "miss")
        self.assertEqual(second["cache"], "hit")
        build.assert_called_once_with(1)

    def test_api_failure_uses_bundled_demo_weather(self):
        service = WeatherOutlookService(
            summary_path=ROOT / "artifacts" / "quarterly_summary.csv",
            demo_path=ROOT / "data" / "demo_weather.json",
        )
        with patch.object(service, "_build_outlook", side_effect=URLError("offline")):
            outlook = service.get_outlook(1)
        self.assertTrue(outlook["is_demo"])
        self.assertEqual(outlook["mode"], "demo")
        self.assertEqual(len(outlook["daily"]), 90)
        self.assertTrue(outlook["fallback_reason"])

    def test_advice_triggers_for_heat_and_excess_rain(self):
        advice = generate_recommendations(
            "Cassava, fresh tubers",
            {
                "RAINFALL": 500.0, "TMAX": 38.0, "HEAT_STRESS_DAYS": 6.0,
                "SOIL_MOISTURE": 0.3, "RH": 80.0,
            },
            {"RAINFALL": 300.0},
        )
        triggers = " ".join(item["trigger"] for item in advice).lower()
        self.assertIn("heat stress", triggers)
        self.assertIn("excess moisture", triggers)


if __name__ == "__main__":
    unittest.main()
