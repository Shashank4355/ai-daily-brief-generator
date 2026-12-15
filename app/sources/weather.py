"""Weather via Open-Meteo (free, no API key): geocoding + today's forecast."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import httpx

from app.cache import fetch_cache
from app.config import get_settings
from app.models import ContextItem

GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
FIXTURES = Path(__file__).parent / "fixtures"

US_STATES = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California",
    "CO": "Colorado", "CT": "Connecticut", "DE": "Delaware", "FL": "Florida", "GA": "Georgia",
    "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois", "IN": "Indiana", "IA": "Iowa",
    "KS": "Kansas", "KY": "Kentucky", "LA": "Louisiana", "ME": "Maine", "MD": "Maryland",
    "MA": "Massachusetts", "MI": "Michigan", "MN": "Minnesota", "MS": "Mississippi",
    "MO": "Missouri", "MT": "Montana", "NE": "Nebraska", "NV": "Nevada", "NH": "New Hampshire",
    "NJ": "New Jersey", "NM": "New Mexico", "NY": "New York", "NC": "North Carolina",
    "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma", "OR": "Oregon", "PA": "Pennsylvania",
    "RI": "Rhode Island", "SC": "South Carolina", "SD": "South Dakota", "TN": "Tennessee",
    "TX": "Texas", "UT": "Utah", "VT": "Vermont", "VA": "Virginia", "WA": "Washington",
    "WV": "West Virginia", "WI": "Wisconsin", "WY": "Wyoming", "DC": "District of Columbia",
}

# WMO weather interpretation codes -> (label, severity 0..3)
WMO = {
    0: ("clear sky", 0), 1: ("mainly clear", 0), 2: ("partly cloudy", 0), 3: ("overcast", 0),
    45: ("fog", 1), 48: ("freezing fog", 2),
    51: ("light drizzle", 0), 53: ("drizzle", 1), 55: ("heavy drizzle", 1),
    56: ("freezing drizzle", 2), 57: ("heavy freezing drizzle", 2),
    61: ("light rain", 1), 63: ("rain", 1), 65: ("heavy rain", 2),
    66: ("freezing rain", 3), 67: ("heavy freezing rain", 3),
    71: ("light snow", 1), 73: ("snow", 2), 75: ("heavy snow", 3), 77: ("snow grains", 1),
    80: ("rain showers", 1), 81: ("heavy rain showers", 2), 82: ("violent rain showers", 3),
    85: ("snow showers", 2), 86: ("heavy snow showers", 3),
    95: ("thunderstorms", 3), 96: ("thunderstorms with hail", 3), 99: ("severe thunderstorms with hail", 3),
}
SNOW_CODES = {71, 73, 75, 77, 85, 86}


@dataclass
class Place:
    name: str
    admin1: str
    country: str
    country_code: str
    latitude: float
    longitude: float
    timezone: str

    @property
    def label(self) -> str:
        parts = [self.name, self.admin1 if self.admin1 != self.name else "", self.country_code]
        return ", ".join(p for p in parts if p)

    @property
    def imperial(self) -> bool:
        return self.country_code in {"US", "LR", "MM"}


def _pick_place(results: list[dict], qualifier: str) -> dict:
    if not qualifier:
        return results[0]
    q = qualifier.strip().lower()
    full = US_STATES.get(qualifier.strip().upper(), "").lower()
    for r in results:
        fields = [str(r.get(k, "")).lower() for k in ("admin1", "country", "country_code")]
        if q in fields or (full and full in fields) or any(q and q in f for f in fields if len(q) > 2):
            return r
    return results[0]


async def geocode(location: str, client: httpx.AsyncClient) -> Place:
    settings = get_settings()
    if settings.use_mock_data:
        data = json.loads((FIXTURES / "geocode.json").read_text(encoding="utf-8"))
        return Place(**data)

    key = f"geo:{location.strip().lower()}"
    if cached := fetch_cache.get(key):
        return cached

    name, _, qualifier = location.partition(",")
    resp = await client.get(GEOCODE_URL, params={"name": name.strip(), "count": 10, "language": "en"})
    resp.raise_for_status()
    results = resp.json().get("results") or []
    if not results:
        raise LookupError(f"Could not find a place called '{location}'")
    r = _pick_place(results, qualifier)
    place = Place(
        name=r["name"],
        admin1=r.get("admin1", ""),
        country=r.get("country", ""),
        country_code=r.get("country_code", ""),
        latitude=r["latitude"],
        longitude=r["longitude"],
        timezone=r.get("timezone", "UTC"),
    )
    fetch_cache.set(key, place, 24 * 3600)
    return place


async def fetch_forecast(place: Place, client: httpx.AsyncClient) -> tuple[dict, str]:
    """Returns (raw forecast json, status) where status is live|cached|mock."""
    settings = get_settings()
    if settings.use_mock_data:
        return json.loads((FIXTURES / "forecast.json").read_text(encoding="utf-8")), "mock"

    # ~11 km geo cell: everyone in the same area shares one fetch.
    key = f"wx:{round(place.latitude, 1)}:{round(place.longitude, 1)}:{place.imperial}"
    if cached := fetch_cache.get(key):
        return cached, "cached"

    params = {
        "latitude": place.latitude,
        "longitude": place.longitude,
        "timezone": place.timezone or "auto",
        "forecast_days": 1,
        "current": "temperature_2m,apparent_temperature,weather_code,wind_speed_10m",
        "daily": ",".join([
            "weather_code", "temperature_2m_max", "temperature_2m_min",
            "precipitation_probability_max", "precipitation_sum", "wind_speed_10m_max",
            "wind_gusts_10m_max", "uv_index_max", "sunrise", "sunset",
        ]),
        "hourly": "precipitation_probability",
    }
    if place.imperial:
        params |= {"temperature_unit": "fahrenheit", "wind_speed_unit": "mph", "precipitation_unit": "inch"}
    resp = await client.get(FORECAST_URL, params=params)
    resp.raise_for_status()
    data = resp.json()
    fetch_cache.set(key, data, settings.cache_ttl_s)
    return data, "live"


def forecast_to_items(data: dict, place: Place) -> list[ContextItem]:
    """Normalize an Open-Meteo response into context items with severity signals."""
    cur = data.get("current", {})
    day = {k: (v[0] if isinstance(v, list) and v else v) for k, v in data.get("daily", {}).items()}
    units = data.get("daily_units", {})
    t_unit = units.get("temperature_2m_max", "°C")
    w_unit = units.get("wind_speed_10m_max", "km/h").replace("mp/h", "mph")
    imperial = "F" in t_unit

    code = int(day.get("weather_code", cur.get("weather_code", 0)) or 0)
    label, severity = WMO.get(code, ("mixed conditions", 0))
    t_max, t_min = day.get("temperature_2m_max"), day.get("temperature_2m_min")
    rain_p = day.get("precipitation_probability_max") or 0
    gust = day.get("wind_gusts_10m_max") or day.get("wind_speed_10m_max") or 0
    uv = day.get("uv_index_max") or 0

    flags: list[str] = []
    hot, cold, windy = (95, 10, 40) if imperial else (35, -12, 65)
    if t_max is not None and t_max >= hot:
        flags.append("extreme heat")
        severity = max(severity, 2)
    if t_min is not None and t_min <= cold:
        flags.append("extreme cold")
        severity = max(severity, 2)
    if gust >= windy:
        flags.append("strong wind gusts")
        severity = max(severity, 2)
    snowy = code in SNOW_CODES
    if rain_p >= 60:
        flags.append("snow likely - allow extra travel time" if snowy else "rain likely - bring an umbrella")
        severity = max(severity, 1)
    if uv >= 8:
        flags.append("very high UV")
        severity = max(severity, 1)

    # When is precipitation most likely?
    wet_window = ""
    hourly = data.get("hourly", {})
    probs, times = hourly.get("precipitation_probability") or [], hourly.get("time") or []
    wet_hours = [t[11:16] for t, p in zip(times, probs) if p is not None and p >= 50]
    if wet_hours:
        wet_window = f" Precipitation most likely {wet_hours[0]}-{wet_hours[-1]}."

    summary = (
        f"{label.capitalize()} in {place.label}. High {t_max:.0f}{t_unit}, low {t_min:.0f}{t_unit}"
        if t_max is not None and t_min is not None
        else f"{label.capitalize()} in {place.label}."
    )
    if cur.get("temperature_2m") is not None:
        summary += f"; currently {cur['temperature_2m']:.0f}{t_unit}"
        if cur.get("apparent_temperature") is not None:
            summary += f" (feels like {cur['apparent_temperature']:.0f}{t_unit})"
    summary += f". {'Snow' if snowy else 'Rain'} chance {rain_p:.0f}%, gusts up to {gust:.0f} {w_unit}, UV {uv:.0f}."
    summary += wet_window
    if flags:
        summary += " Alerts: " + "; ".join(flags) + "."

    return [
        ContextItem(
            id="w1",
            source="weather",
            title=f"Weather today in {place.name}: {label}" + (f" ({', '.join(flags)})" if flags else ""),
            summary=summary,
            url=f"https://open-meteo.com/en/docs#latitude={place.latitude}&longitude={place.longitude}",
            topic="weather",
            signals={
                "severity": severity,
                "rain_probability": rain_p,
                "wmo_code": code,
                "flags": ", ".join(flags),
            },
        )
    ]
