"""Explainable threshold-based agronomic recommendations."""

from __future__ import annotations

from typing import Any


def generate_recommendations(
    crop: str,
    weather: dict[str, float],
    quarterly_normal: dict[str, float],
) -> list[dict[str, str]]:
    rainfall = float(weather.get("RAINFALL", 0.0))
    tmax = float(weather.get("TMAX", 0.0))
    heat_days = float(weather.get("HEAT_STRESS_DAYS", 0.0))
    soil_moisture = float(weather.get("SOIL_MOISTURE", 0.0))
    humidity = float(weather.get("RH", 0.0))
    normal_rain = float(quarterly_normal.get("RAINFALL", 0.0))
    rain_ratio = rainfall / normal_rain if normal_rain > 0 else 1.0
    advice: list[dict[str, str]] = []

    if heat_days > 0 or tmax >= 35.0:
        advice.append({
            "severity": "High" if heat_days >= 5 or tmax >= 38.0 else "Moderate",
            "trigger": (
                f"Heat stress risk: {heat_days:.0f} projected days above 35°C "
                f"(quarter maximum {tmax:.1f}°C)"
            ),
            "action": (
                "Use organic mulch to reduce soil heating; irrigate near dawn or dusk, "
                "and avoid transplanting or fertilizer top-dressing during peak heat."
            ),
        })

    if rain_ratio >= 1.25 or soil_moisture >= 0.40:
        crop_action = (
            "Clear drainage channels and raise planting ridges to reduce tuber waterlogging "
            "and root-rot risk."
            if "Cassava" in crop or "Camote" in crop
            else "Clear field drains, support fruiting pseudostems, and monitor for fungal leaf disease."
        )
        advice.append({
            "severity": "High",
            "trigger": (
                f"Excess moisture risk: {rainfall:.1f} mm projected rainfall "
                f"({rain_ratio:.0%} of the quarterly normal), soil moisture {soil_moisture:.2f}"
            ),
            "action": crop_action,
        })
    elif rain_ratio <= 0.75 or (0.0 < soil_moisture < 0.15):
        advice.append({
            "severity": "High" if rain_ratio <= 0.50 else "Moderate",
            "trigger": (
                f"Dry-spell risk: {rainfall:.1f} mm projected rainfall "
                f"({rain_ratio:.0%} of the quarterly normal), soil moisture {soil_moisture:.2f}"
            ),
            "action": (
                "Conserve moisture with crop-residue mulch and schedule supplemental drip "
                "irrigation during establishment and active yield formation."
            ),
        })

    if humidity >= 86.0:
        advice.append({
            "severity": "Moderate",
            "trigger": f"Fungal disease-conducive humidity: {humidity:.1f}% projected mean RH",
            "action": (
                "Improve airflow through appropriate canopy management and inspect leaves "
                "regularly for fungal symptoms; follow local integrated pest-management guidance."
            ),
        })

    if not advice:
        advice.append({
            "severity": "Normal",
            "trigger": "No configured heat, excess-moisture, or dry-spell threshold was crossed",
            "action": (
                "Continue routine crop monitoring, field sanitation, and soil-test-based "
                "fertilizer and irrigation practices."
            ),
        })
    return advice


def quarter_climatology(engine: Any, crop: str, quarter: int) -> dict[str, float]:
    """Return the trained model's historical quarterly normal for rule comparisons."""
    crop_artifact = engine.artifacts[crop]
    return {
        column: float(values.get(quarter, 0.0))
        for column, values in crop_artifact["clim_map"].items()
    }
