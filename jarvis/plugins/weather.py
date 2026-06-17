"""
jarvis/plugins/weather.py - Weather via OpenWeatherMap with response caching.
"""
from __future__ import annotations

import logging
from typing import Any

import requests

from ..core.config import cfg
from ..core.plugin import Plugin
from ..core.state import state

logger = logging.getLogger("jarvis.weather")


class WeatherPlugin(Plugin):
    name = "weather"

    def tools(self) -> list[dict]:
        return [
            {
                "name": "get_weather",
                "description": "Get current weather for a city. Use when user asks about weather, temperature, rain, humidity, etc.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "city": {
                            "type": "string",
                            "description": f"City name. Defaults to {cfg.get('user', 'default_city')} if not specified.",
                        },
                        "units": {
                            "type": "string",
                            "enum": ["metric", "imperial", "standard"],
                            "description": "Unit system: metric (Celsius), imperial (Fahrenheit), standard (Kelvin). Default metric.",
                            "default": "metric",
                        },
                    },
                },
            },
            {
                "name": "get_forecast",
                "description": "Get a multi-day weather forecast for a city. Use when user asks for forecast, 'what's the weather tomorrow', 'will it rain this week'.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "city": {
                            "type": "string",
                            "description": f"City name. Defaults to {cfg.get('user', 'default_city')} if not specified.",
                        },
                        "units": {
                            "type": "string",
                            "enum": ["metric", "imperial", "standard"],
                            "description": "Unit system: metric (Celsius), imperial (Fahrenheit), standard (Kelvin). Default metric.",
                            "default": "metric",
                        },
                    },
                },
            },
        ]

    def run(self, tool_name: str, args: dict[str, Any]) -> str:
        city = (args.get("city") or cfg.get("user", "default_city", default="Delhi")).strip()
        units = args.get("units", "metric")
        match tool_name:
            case "get_weather":
                return self._current(city, units)
            case "get_forecast":
                return self._forecast(city, units)
        return "Unknown weather command."

    def _current(self, city: str, units: str) -> str:
        cache_key = f"weather:{city.lower()}:{units}"
        cached = state.cache_get(cache_key)
        if cached:
            logger.debug("Weather cache hit for %s", city)
            return cached

        api_key = cfg.get_env("OPENWEATHER_API_KEY")
        if not api_key:
            return "OpenWeather API key not set. Add OPENWEATHER_API_KEY to your .env file."

        try:
            url = (
                f"https://api.openweathermap.org/data/2.5/weather"
                f"?q={city}&appid={api_key}&units={units}"
            )
            data = requests.get(url, timeout=5).json()
            if data.get("cod") != 200:
                return f"Could not find weather for {city}."

            temp   = data["main"]["temp"]
            feels  = data["main"]["feels_like"]
            desc   = data["weather"][0]["description"]
            hum    = data["main"]["humidity"]
            wind   = data["wind"]["speed"]
            unit_label = "C" if units == "metric" else "F" if units == "imperial" else "K"

            result = (
                f"In {city} it is {temp:.1f} degrees {unit_label}, feels like {feels:.1f}, "
                f"{desc}, humidity {hum} percent, wind {wind} metres per second."
            )

            ttl = int(cfg.get("cache", "weather_ttl", default=600))
            state.cache_set(cache_key, result, ttl)
            return result

        except requests.RequestException as e:
            logger.error("Weather request failed: %s", e)
            return "Weather lookup failed. Check your internet connection."

    def _forecast(self, city: str, units: str) -> str:
        cache_key = f"forecast:{city.lower()}:{units}"
        cached = state.cache_get(cache_key)
        if cached:
            logger.debug("Forecast cache hit for %s", city)
            return cached

        api_key = cfg.get_env("OPENWEATHER_API_KEY")
        if not api_key:
            return "OpenWeather API key not set. Add OPENWEATHER_API_KEY to your .env file."

        try:
            url = (
                f"https://api.openweathermap.org/data/2.5/forecast"
                f"?q={city}&appid={api_key}&units={units}"
            )
            data = requests.get(url, timeout=5).json()
            if data.get("cod") != "200":
                return f"Could not find forecast for {city}."

            unit_label = "C" if units == "metric" else "F" if units == "imperial" else "K"

            # Group by day, take midday reading per day
            days: dict[str, dict] = {}
            for item in data.get("list", []):
                dt_txt = item.get("dt_txt", "")
                date_part = dt_txt.split(" ")[0]
                # Prefer 12:00 readings
                if "12:00" not in dt_txt:
                    if date_part not in days:
                        days[date_part] = item
                    continue
                days[date_part] = item

            lines = []
            for date_str, item in list(days.items())[:5]:
                try:
                    from datetime import datetime
                    dt = datetime.strptime(date_str, "%Y-%m-%d")
                    day_name = dt.strftime("%A")
                except Exception:
                    day_name = date_str

                main = item.get("main", {})
                temp = main.get("temp")
                desc = item["weather"][0]["description"] if item.get("weather") else "unknown"
                if temp is not None:
                    lines.append(f"{day_name}: {temp:.0f}{unit_label}, {desc}")

            if not lines:
                return f"No forecast data available for {city}."

            result = f"5-day forecast for {city}: " + " | ".join(lines)

            # Cache for 3 hours
            state.cache_set(cache_key, result, 10800)
            return result

        except requests.RequestException as e:
            logger.error("Forecast request failed: %s", e)
            return "Forecast lookup failed. Check your internet connection."
