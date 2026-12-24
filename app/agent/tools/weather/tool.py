"""
Weather tool - provides weather information for locations.

This is a decorator-based tool example.
"""

import json
import datetime
from urllib.parse import quote_plus
from ..ToolBase import tool
from app.lib.network import fetchHtml


def _estimateTimeOfDay(observed: str) -> str:
    # 'observed' requires '10:00 AM' format
    # 8pm to 4am is night
    # 4am to 12pm is morning
    # 12pm to 4pm is afternoon
    # 4pm to 8pm is evening

    if not observed:
        return "daytime"

    time = datetime.datetime.strptime(observed, "%I:%M %p").time()

    if time >= datetime.time(20, 0) or time < datetime.time(4, 0):
        return "night"
    elif time >= datetime.time(4, 0) and time < datetime.time(12, 0):
        return "morning"
    elif time >= datetime.time(12, 0) and time < datetime.time(16, 0):
        return "afternoon"
    elif time >= datetime.time(16, 0) and time < datetime.time(20, 0):
        return "evening"
    else:
        return "daytime"


def _estimateTemperature(temp: str) -> str:
    # 'temp' requires '10F (10C)' format
    # 0F to 32F is cold
    # 32F to 50F is cool
    # 50F to 70F is warm
    # 70F to 90F is hot
    # 90F to 100F is very hot
    # 100F to 120F is extremely hot
    # 120F+ is dangerously hot

    if not temp:
        return "temperature"

    temp_f = int(temp.split(" ")[0][:-1])
    if temp_f < -20:
        return "dangerously cold"
    elif temp_f <= 0:
        return "freezing"
    elif temp_f <= 32:
        return "cold"
    elif temp_f <= 50:
        return "cool"
    elif temp_f <= 70:
        return "warm"
    elif temp_f <= 90:
        return "hot"
    elif temp_f <= 100:
        return "very hot"
    elif temp_f <= 120:
        return "extremely hot"
    else:
        return "dangerously hot"


def _normalizeWeatherType(weather: str) -> str:
    weather = weather.lower()

    if weather == "rain":
        return "rainy"

    return weather


def process_weather_json(json_text: str) -> str:
    """
    https://wttr.in/:help
    """
    # decode
    try:
        weather_data = json.loads(json_text)

        if not weather_data["current_condition"]:
            return "Error: no current condition data."

        current = weather_data["current_condition"][0]
        feels_like_f = current["FeelsLikeF"]
        feels_like_c = current["FeelsLikeC"]
        temp_f = current["temp_F"]
        temp_c = current["temp_C"]

        temps = f"{temp_f}F ({temp_c}C)"

        if temp_f != feels_like_f:
            temps = f"{temps}, feels like {feels_like_f}F ({feels_like_c}C)"

        humidity = current["humidity"]
        desc = current["weatherDesc"][0]["value"]

        wind_mph = current["windspeedMiles"]
        wind_kph = current["windspeedKmph"]
        wind_dir = current["winddir16Point"]

        # wttr.in doesn't always include the local time
        observed = current.get("localObsDateTime")
        observed = (
            f"{observed}, local" if observed else f"{current['observation_time']} UTC"
        )

        if (
            not weather_data.get("nearest_area", None)
            or len(weather_data["nearest_area"]) < 1
        ):
            where = "Unknown...?"
        else:
            where = weather_data["nearest_area"][0]["areaName"][0]["value"]
            where2 = weather_data["nearest_area"][0]["region"][0]["value"]

            where = f"{where}, {where2}"

        # imagegen_prompt = buildImageGenPrompt(
        #     where,
        #     desc,
        #     temps,
        #     wind_dir,
        #     wind_mph,
        #     wind_kph,
        #     humidity,
        #     observed,
        # )

        return f"Weather for {where}: {desc} at 🌡 {temps}, winds 🌬 {wind_dir} at {wind_mph}mph ({wind_kph}kph), 💦 humidity at {humidity}%. (⏰ As of {observed}.)"
    # imagegen_prompt,

    except json.decoder.JSONDecodeError:
        return "Error: could not decode JSON."


@tool(
    expertise_areas=["weather", "climate", "meteorology", "forecasting", "temperature"]
)
def get_weather(location: str) -> str:
    """Get weather for a location."""
    try:
        url_query = f"https://wttr.in/{quote_plus(location)}?format=j1"
        # response = requests.get(url_query, timeout=12, allow_redirects=True)
        content = fetchHtml(url_query, bypass_cache=True)
        return process_weather_json(content)

    except Exception as e:
        return "WTTR PROBLEMS: " + str(e)
