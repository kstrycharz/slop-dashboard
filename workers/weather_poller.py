"""
Fetches weather from Open-Meteo (free, no API key).
Location comes from env vars or the admin portal (Redis config override).
"""
import json
import logging
import os
import time
from datetime import datetime, timezone

import httpx
import redis

logging.basicConfig(level=logging.INFO, format="%(asctime)s [weather] %(message)s")
log = logging.getLogger(__name__)

REDIS_URL = os.getenv("REDIS_URL", "redis://redis:6379")
POLL_INTERVAL = int(os.getenv("WEATHER_POLL_INTERVAL", 900))
LAT = float(os.getenv("WEATHER_LAT", 40.7128))
LON = float(os.getenv("WEATHER_LON", -74.0060))
LOCATION = os.getenv("WEATHER_LOCATION_NAME", "New York, NY")

WMO_CONDITIONS = {
    0: "Clear sky", 1: "Mainly clear", 2: "Partly cloudy", 3: "Overcast",
    45: "Fog", 48: "Icy fog",
    51: "Light drizzle", 53: "Drizzle", 55: "Heavy drizzle",
    61: "Light rain", 63: "Rain", 65: "Heavy rain",
    71: "Light snow", 73: "Snow", 75: "Heavy snow", 77: "Snow grains",
    80: "Rain showers", 81: "Heavy showers", 82: "Violent showers",
    85: "Snow showers", 86: "Heavy snow showers",
    95: "Thunderstorm", 96: "Thunderstorm w/ hail", 99: "Thunderstorm w/ heavy hail",
}

WIND_DIRS = ["N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE",
             "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW"]


def degrees_to_direction(deg: float) -> str:
    return WIND_DIRS[int((deg + 11.25) / 22.5) % 16]


def c_to_f(c: float) -> float:
    return round(c * 9 / 5 + 32, 1)


def kmh_to_mph(kmh: float) -> float:
    return round(kmh * 0.621371, 1)


def km_to_miles(km: float) -> float:
    return round(km * 0.621371, 1)


def poll(r: redis.Redis):
    # Allow runtime override from Redis config (set via admin portal)
    lat, lon, location = LAT, LON, LOCATION
    try:
        cfg_raw = r.get("config:weather")
        if cfg_raw:
            cfg = json.loads(cfg_raw)
            lat      = float(cfg.get("lat", lat))
            lon      = float(cfg.get("lon", lon))
            location = cfg.get("location", location)
    except Exception:
        pass

    url = (
        f"https://api.open-meteo.com/v1/forecast"
        f"?latitude={lat}&longitude={lon}"
        f"&current=temperature_2m,apparent_temperature,weather_code,"
        f"relative_humidity_2m,wind_speed_10m,wind_direction_10m,visibility"
        f"&daily=weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max"
        f"&temperature_unit=celsius&wind_speed_unit=kmh&forecast_days=7"
        f"&timezone=America/New_York"
    )

    with httpx.Client(timeout=15) as client:
        resp = client.get(url)
        resp.raise_for_status()
        data = resp.json()

    cur = data["current"]
    daily = data["daily"]

    current = {
        "location": location,
        "temperature_f": c_to_f(cur["temperature_2m"]),
        "feels_like_f": c_to_f(cur["apparent_temperature"]),
        "condition": WMO_CONDITIONS.get(cur["weather_code"], "Unknown"),
        "humidity": cur["relative_humidity_2m"],
        "wind_mph": kmh_to_mph(cur["wind_speed_10m"]),
        "wind_direction": degrees_to_direction(cur["wind_direction_10m"]),
        "visibility_miles": km_to_miles(cur.get("visibility", 10000) / 1000),
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }

    forecast = []
    for i in range(len(daily["time"])):
        forecast.append({
            "date": daily["time"][i],
            "high_f": c_to_f(daily["temperature_2m_max"][i]),
            "low_f": c_to_f(daily["temperature_2m_min"][i]),
            "condition": WMO_CONDITIONS.get(daily["weather_code"][i], "Unknown"),
            "precipitation_chance": daily["precipitation_probability_max"][i] or 0,
        })

    result = {"current": current, "forecast": forecast}
    result_json = json.dumps(result, default=str)
    r.setex("weather:current", POLL_INTERVAL * 4, result_json)
    r.publish("weather:current", result_json)
    log.info(f"Weather updated: {current['temperature_f']}°F {current['condition']}")


if __name__ == "__main__":
    r = redis.from_url(REDIS_URL, decode_responses=True)
    while True:
        try:
            poll(r)
        except Exception as e:
            log.error(f"Weather poll error: {e}")
        time.sleep(POLL_INTERVAL)
