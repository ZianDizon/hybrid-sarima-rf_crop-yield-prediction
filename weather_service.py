"""Cached weather integration for Open-Meteo and the OpenWeatherMap free API."""

from __future__ import annotations

import json
import os
import threading
import time
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import urlopen

import pandas as pd

LATITUDE = 14.5814
LONGITUDE = 121.3693
TIMEZONE = "Asia/Manila"
UTC_PLUS_8 = timezone(timedelta(hours=8))
SHORT_TERM_DAYS = 14
OUTLOOK_DAYS = 90
OPEN_METEO_FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
OPEN_METEO_SEASONAL_URL = "https://seasonal-api.open-meteo.com/v1/seasonal"
OPEN_WEATHER_CURRENT_URL = "https://api.openweathermap.org/data/2.5/weather"
OPEN_WEATHER_FORECAST_URL = "https://api.openweathermap.org/data/2.5/forecast"
DAILY_FIELDS = [
    "temperature_2m_max",
    "temperature_2m_min",
    "temperature_2m_mean",
    "precipitation_sum",
    "relative_humidity_2m_mean",
    "soil_moisture_0_to_7cm_mean",
    "et0_fao_evapotranspiration",
    "shortwave_radiation_sum",
]
FEATURE_COLUMNS = [
    "RAINFALL", "TMAX", "TMIN", "TMEAN", "RH", "GDD",
    "HEAT_STRESS_DAYS", "SOIL_MOISTURE", "ET0", "SOLAR_RADIATION",
]


def _request_json(url: str, timeout: int = 20) -> dict[str, Any]:
    with urlopen(url, timeout=timeout) as response:
        return json.load(response)


def _finite(value: Any) -> float | None:
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if pd.notna(number) else None


def _quarter_bounds(day: date, quarter: int) -> tuple[date, date]:
    year = day.year + (1 if quarter <= ((day.month - 1) // 3 + 1) else 0)
    month = 1 + (quarter - 1) * 3
    start = date(year, month, 1)
    next_start = date(year + (quarter == 4), 1 if quarter == 4 else month + 3, 1)
    return start, next_start - timedelta(days=1)


def _mean(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


class WeatherOutlookService:
    """Fetch and blend weather sources, with bounded in-memory caching and demo fallback."""

    def __init__(
        self,
        summary_path: str | Path = "artifacts/quarterly_summary.csv",
        demo_path: str | Path = "data/demo_weather.json",
        cache_ttl_seconds: int = 4 * 60 * 60,
    ):
        self.summary_path = Path(summary_path)
        self.demo_path = Path(demo_path)
        self.cache_ttl_seconds = cache_ttl_seconds
        self._cache: dict[int, tuple[float, dict[str, Any]]] = {}
        self._lock = threading.Lock()

    def get_outlook(self, target_quarter: int) -> dict[str, Any]:
        now = time.monotonic()
        with self._lock:
            cached = self._cache.get(target_quarter)
            if cached and now - cached[0] < self.cache_ttl_seconds:
                result = deepcopy(cached[1])
                result["cache"] = "hit"
                return result
        try:
            result = self._build_outlook(target_quarter)
        except (OSError, URLError, TimeoutError, ValueError, KeyError) as exc:
            result = self._demo_outlook(target_quarter, str(exc))
        with self._lock:
            self._cache[target_quarter] = (time.monotonic(), deepcopy(result))
        result["cache"] = "miss"
        return result

    def _build_outlook(self, target_quarter: int) -> dict[str, Any]:
        today = datetime.now(UTC_PLUS_8).date()
        quarter_number = (today.month - 1) // 3 + 1
        elapsed_days = (today - date(today.year, 1 + 3 * (quarter_number - 1), 1)).days
        forecast_url = self._open_meteo_url(
            OPEN_METEO_FORECAST_URL,
            daily=True,
            past_days=min(elapsed_days, 92),
            forecast_days=SHORT_TERM_DAYS,
            current=True,
        )
        open_meteo = _request_json(forecast_url)
        forecast_daily = self._parse_open_meteo_daily(open_meteo)

        source_errors: list[str] = []
        source_names = ["Open-Meteo"]
        owm_daily: dict[str, dict[str, float]] = {}
        owm_current: dict[str, float | None] | None = None
        api_key = os.getenv("OPENWEATHERMAP_API_KEY")
        if api_key:
            try:
                owm_daily = self._fetch_openweather_daily(api_key)
                owm_current = self._fetch_openweather_current(api_key)
                source_names.append("OpenWeatherMap")
            except (OSError, URLError, TimeoutError, ValueError, KeyError) as exc:
                source_errors.append(f"OpenWeatherMap unavailable: {exc}")
        else:
            source_errors.append("OpenWeatherMap skipped: OPENWEATHERMAP_API_KEY is not configured.")

        seasonal_daily: dict[str, dict[str, float]] = {}
        try:
            seasonal_url = self._open_meteo_url(
                OPEN_METEO_SEASONAL_URL,
                daily=True,
                forecast_days=OUTLOOK_DAYS,
                current=False,
            )
            seasonal_daily = self._parse_open_meteo_daily(_request_json(seasonal_url))
            source_names.append("Open-Meteo Seasonal")
        except (OSError, URLError, TimeoutError, ValueError, KeyError) as exc:
            source_errors.append(f"Seasonal forecast unavailable; using historical climatology: {exc}")

        climatology = self._load_climatology()
        daily_outlook: list[dict[str, Any]] = []
        for offset in range(OUTLOOK_DAYS):
            day = today + timedelta(days=offset)
            key = day.isoformat()
            normal = self._daily_climatology(climatology, day)
            if offset < SHORT_TERM_DAYS:
                om = forecast_daily.get(key)
                owm = owm_daily.get(key)
                weather = self._blend_short_term(om, owm, normal)
                segment = "ensemble_1_14_day"
                label = "Open-Meteo + OpenWeatherMap" if owm else "Open-Meteo"
            else:
                seasonal = seasonal_daily.get(key)
                weather = self._blend_seasonal(seasonal, normal)
                segment = "seasonal_15_90_day"
                label = "Open-Meteo Seasonal + historical climatology" if seasonal else "historical climatology"
            daily_outlook.append({
                "date": key,
                "segment": segment,
                "source": label,
                **weather,
            })

        start, end = _quarter_bounds(today, target_quarter)
        target_days: list[dict[str, Any]] = []
        elapsed_days_records: list[dict[str, Any]] = []
        # Recent Open-Meteo history fills elapsed current-quarter days; station daily logs
        # are not present in the quarterly CSV and therefore are not represented as observed.
        current_quarter_start = date(today.year, 1 + 3 * (quarter_number - 1), 1)
        for key, record in forecast_daily.items():
            record_date = date.fromisoformat(key)
            if current_quarter_start <= record_date < today:
                elapsed_days_records.append({"date": key, **record})

        by_date = {row["date"]: row for row in daily_outlook}
        for day in pd.date_range(start, end, freq="D"):
            key = day.date().isoformat()
            if key in by_date:
                target_days.append(by_date[key])
            elif key in forecast_daily and key < today.isoformat():
                target_days.append({"date": key, **forecast_daily[key]})
            else:
                target_days.append({
                    "date": key,
                    "segment": "historical_climatology_extension",
                    "source": "historical climatology",
                    **self._daily_climatology(climatology, day.date()),
                })

        source_notes = list(source_errors)
        if api_key:
            source_notes.append(
                "OpenWeatherMap's free forecast covers five days; it is blended where "
                "available in days 1–5, while days 6–14 use Open-Meteo."
            )
        return {
            "mode": "live" if not source_errors else "partial",
            "is_demo": False,
            "location": {
                "name": "PAGASA Tanay, Rizal",
                "latitude": LATITUDE,
                "longitude": LONGITUDE,
            },
            "generated_at": datetime.now(UTC_PLUS_8).isoformat(),
            "target_quarter": f"Q{target_quarter}",
            "quarter_start": start.isoformat(),
            "quarter_end": end.isoformat(),
            "current": self._blend_current(
                self._parse_current(open_meteo.get("current", {})), owm_current
            ),
            "elapsed_current_quarter": {
                "days": elapsed_days_records,
                "source": "Open-Meteo recent history (CSV contains no daily station logs)",
                "station_daily_logs_available": False,
            },
            "daily": daily_outlook,
            "quarter_daily": target_days,
            "weather_features": self._aggregate_features(target_days),
            "sources": source_names,
            "source_notes": source_notes,
        }

    @staticmethod
    def _open_meteo_url(
        base_url: str,
        *,
        daily: bool,
        past_days: int = 0,
        forecast_days: int,
        current: bool,
    ) -> str:
        params: dict[str, Any] = {
            "latitude": LATITUDE,
            "longitude": LONGITUDE,
            "timezone": TIMEZONE,
            "forecast_days": forecast_days,
        }
        if daily:
            params["daily"] = ",".join(DAILY_FIELDS)
        if past_days:
            params["past_days"] = past_days
        if current:
            params["current"] = "temperature_2m,relative_humidity_2m,precipitation,wind_speed_10m"
        return f"{base_url}?{urlencode(params)}"

    @staticmethod
    def _parse_open_meteo_daily(payload: dict[str, Any]) -> dict[str, dict[str, float]]:
        daily = payload.get("daily", {})
        if not daily.get("time"):
            raise ValueError("Weather provider response has no daily forecast.")
        values: dict[str, dict[str, float]] = {}
        for index, key in enumerate(daily["time"]):
            def at(field: str) -> float | None:
                entries = daily.get(field, [])
                return _finite(entries[index]) if index < len(entries) else None

            tmax = at("temperature_2m_max")
            tmin = at("temperature_2m_min")
            tmean = at("temperature_2m_mean")
            if tmean is None and tmax is not None and tmin is not None:
                tmean = (tmax + tmin) / 2
            values[key] = {
                "tmax": tmax,
                "tmin": tmin,
                "tmean": tmean,
                "rainfall": at("precipitation_sum"),
                "rh": at("relative_humidity_2m_mean"),
                "soil_moisture": at("soil_moisture_0_to_7cm_mean"),
                "et0": at("et0_fao_evapotranspiration"),
                "solar_radiation": at("shortwave_radiation_sum"),
            }
        return values

    @staticmethod
    def _parse_current(values: dict[str, Any]) -> dict[str, float | None]:
        return {
            "temperature": _finite(values.get("temperature_2m")),
            "relative_humidity": _finite(values.get("relative_humidity_2m")),
            "precipitation": _finite(values.get("precipitation")),
            "wind_speed": _finite(values.get("wind_speed_10m")),
        }

    @staticmethod
    def _fetch_openweather_daily(api_key: str) -> dict[str, dict[str, float]]:
        params = urlencode({
            "lat": LATITUDE,
            "lon": LONGITUDE,
            "appid": api_key,
            "units": "metric",
        })
        payload = _request_json(f"{OPEN_WEATHER_FORECAST_URL}?{params}")
        grouped: dict[str, dict[str, Any]] = {}
        for item in payload.get("list", []):
            day = (datetime.fromtimestamp(item["dt"], timezone.utc) + timedelta(hours=8)).date().isoformat()
            group = grouped.setdefault(day, {"temps": [], "humidity": [], "rain": 0.0})
            main = item.get("main", {})
            if _finite(main.get("temp")) is not None:
                group["temps"].append(float(main["temp"]))
            if _finite(main.get("humidity")) is not None:
                group["humidity"].append(float(main["humidity"]))
            group["rain"] += float(item.get("rain", {}).get("3h", 0.0) or 0.0)
        return {
            day: {
                "tmax": max(group["temps"]) if group["temps"] else None,
                "tmin": min(group["temps"]) if group["temps"] else None,
                "tmean": _mean(group["temps"]),
                "rainfall": group["rain"],
                "rh": _mean(group["humidity"]),
                "soil_moisture": None,
                "et0": None,
                "solar_radiation": None,
            }
            for day, group in grouped.items()
        }

    @staticmethod
    def _fetch_openweather_current(api_key: str) -> dict[str, float | None]:
        params = urlencode({
            "lat": LATITUDE,
            "lon": LONGITUDE,
            "appid": api_key,
            "units": "metric",
        })
        payload = _request_json(f"{OPEN_WEATHER_CURRENT_URL}?{params}")
        rain = payload.get("rain") or {}
        wind = payload.get("wind") or {}
        return {
            "temperature": _finite(payload.get("main", {}).get("temp")),
            "relative_humidity": _finite(payload.get("main", {}).get("humidity")),
            "precipitation": _finite(rain.get("1h", rain.get("3h", 0.0))),
            "wind_speed": (
                _finite(wind.get("speed")) * 3.6
                if _finite(wind.get("speed")) is not None
                else None
            ),
        }

    @staticmethod
    def _blend_current(
        open_meteo: dict[str, float | None],
        open_weather: dict[str, float | None] | None,
    ) -> dict[str, float | None]:
        open_weather = open_weather or {}
        return {
            key: _mean([value for value in (open_meteo.get(key), open_weather.get(key)) if value is not None])
            for key in ["temperature", "relative_humidity", "precipitation", "wind_speed"]
        }

    def _load_climatology(self) -> dict[int, dict[str, float]]:
        if not self.summary_path.is_file():
            return {}
        summary = pd.read_csv(self.summary_path)
        if "Q_num" not in summary:
            return {}
        means = summary.groupby("Q_num")[FEATURE_COLUMNS].mean(numeric_only=True)
        return {
            int(q): {
                name: float(value)
                for name, value in row.items()
                if pd.notna(value)
            }
            for q, row in means.iterrows()
        }

    @staticmethod
    def _daily_climatology(
        climatology: dict[int, dict[str, float]], day: date
    ) -> dict[str, float | None]:
        quarter = (day.month - 1) // 3 + 1
        normal = climatology.get(quarter, {})
        period = pd.Period(f"{day.year}Q{quarter}")
        quarter_days = (period.end_time - period.start_time).days + 1
        return {
            "tmax": normal.get("TMAX"),
            "tmin": normal.get("TMIN"),
            "tmean": normal.get("TMEAN"),
            "rainfall": normal.get("RAINFALL", 0.0) / quarter_days,
            "rh": normal.get("RH"),
            "soil_moisture": normal.get("SOIL_MOISTURE"),
            "et0": normal.get("ET0", 0.0) / quarter_days,
            "solar_radiation": normal.get("SOLAR_RADIATION", 0.0) / quarter_days,
        }

    @staticmethod
    def _blend_short_term(
        open_meteo: dict[str, float | None] | None,
        open_weather: dict[str, float | None] | None,
        normal: dict[str, float | None],
    ) -> dict[str, float | None]:
        open_meteo = open_meteo or {}
        open_weather = open_weather or {}
        result: dict[str, float | None] = {}
        for key in ["tmax", "tmin", "tmean", "rainfall", "rh"]:
            sources = [
                value for value in (open_meteo.get(key), open_weather.get(key))
                if value is not None
            ]
            result[key] = _mean(sources) if sources else normal.get(key)
        for key in ["soil_moisture", "et0", "solar_radiation"]:
            result[key] = open_meteo.get(key, normal.get(key))
        return result

    @staticmethod
    def _blend_seasonal(
        seasonal: dict[str, float | None] | None,
        normal: dict[str, float | None],
    ) -> dict[str, float | None]:
        seasonal = seasonal or {}
        result: dict[str, float | None] = {}
        for key in [
            "tmax", "tmin", "tmean", "rainfall", "rh",
            "soil_moisture", "et0", "solar_radiation",
        ]:
            forecast_value = seasonal.get(key)
            normal_value = normal.get(key)
            if forecast_value is not None and normal_value is not None:
                result[key] = (forecast_value + normal_value) / 2
            else:
                result[key] = forecast_value if forecast_value is not None else normal_value
        return result

    @staticmethod
    def _aggregate_features(days: list[dict[str, Any]]) -> dict[str, float]:
        def values(key: str) -> list[float]:
            return [
                float(row[key]) for row in days
                if row.get(key) is not None and pd.notna(row.get(key))
            ]

        tmax = values("tmax")
        tmin = values("tmin")
        tmean = values("tmean")
        return {
            "RAINFALL": sum(values("rainfall")),
            "TMAX": max(tmax) if tmax else 0.0,
            "TMIN": min(tmin) if tmin else 0.0,
            "TMEAN": _mean(tmean) or 0.0,
            "RH": _mean(values("rh")) or 0.0,
            "GDD": sum(max(0.0, value - 10.0) for value in tmean),
            "HEAT_STRESS_DAYS": float(sum(value > 35.0 for value in tmax)),
            "SOIL_MOISTURE": _mean(values("soil_moisture")) or 0.0,
            "ET0": sum(values("et0")),
            "SOLAR_RADIATION": sum(values("solar_radiation")),
        }

    def _demo_outlook(self, target_quarter: int, reason: str) -> dict[str, Any]:
        if not self.demo_path.is_file():
            raise FileNotFoundError(f"Weather unavailable and demo fallback missing: {self.demo_path}")
        demo = json.loads(self.demo_path.read_text(encoding="utf-8"))
        today = datetime.now(UTC_PLUS_8).date()
        start, end = _quarter_bounds(today, target_quarter)
        template = demo["daily_template"]
        daily: list[dict[str, Any]] = []
        target_days: list[dict[str, Any]] = []
        for offset in range(OUTLOOK_DAYS):
            day = today + timedelta(days=offset)
            row = {
                "date": day.isoformat(),
                "segment": "demo_simulation",
                "source": "bundled mock weather",
                **template,
            }
            daily.append(row)
        for day in pd.date_range(start, end, freq="D"):
            target_days.append({
                "date": day.date().isoformat(),
                "segment": "demo_simulation",
                "source": "bundled mock weather",
                **template,
            })
        return {
            "mode": "demo",
            "is_demo": True,
            "fallback_reason": reason,
            "location": {
                "name": "PAGASA Tanay, Rizal",
                "latitude": LATITUDE,
                "longitude": LONGITUDE,
            },
            "generated_at": datetime.now(UTC_PLUS_8).isoformat(),
            "target_quarter": f"Q{target_quarter}",
            "quarter_start": start.isoformat(),
            "quarter_end": end.isoformat(),
            "current": demo["current"],
            "elapsed_current_quarter": {
                "days": [],
                "source": "bundled mock weather",
                "station_daily_logs_available": False,
            },
            "daily": daily,
            "quarter_daily": target_days,
            "weather_features": demo["weather_features"],
            "sources": ["bundled mock weather JSON"],
            "source_notes": [reason],
        }
