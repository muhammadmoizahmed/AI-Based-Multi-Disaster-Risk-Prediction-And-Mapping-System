"""
Weather service for fetching real-time and forecast data from OpenWeatherMap
"""
import os
import requests
import time
from dotenv import load_dotenv
from typing import Dict, Any, Optional
from datetime import datetime, timedelta

from utils.helpers import PAKISTAN_CITIES, find_pakistan_city, search_pakistan_cities

load_dotenv(os.path.join(os.path.dirname(__file__), '..', '..', '.env'))

# `open_weather_api` is the primary key name; `openweathermap_api_key` is kept
# as a legacy alias so existing deployments keep working.
OPENWEATHERMAP_API_KEY = (
    os.getenv('open_weather_api', '').strip()
    or os.getenv('openweathermap_api_key', '').strip()
)

# Caching mechanism (in-memory)
_cache = {}
CACHE_TTL = 300  # 5 minutes

def _get_cache_key(key: str) -> str:
    """Generate cache key"""
    return f"weather:{key}"

def _get_from_cache(key: str) -> Optional[Any]:
    """Get value from cache"""
    cache_key = _get_cache_key(key)
    if cache_key in _cache:
        cached_data, timestamp = _cache[cache_key]
        if time.time() - timestamp < CACHE_TTL:
            return cached_data
        del _cache[cache_key]
    return None

def _set_to_cache(key: str, data: Any):
    """Store value in cache"""
    _cache[_get_cache_key(key)] = (data, time.time())

def get_location_from_ip(ip_address: Optional[str] = None) -> Dict[str, Any]:
    """
    Get location (city, country, coordinates) from IP address using ipapi.co
    """
    try:
        url = "https://ipapi.co/json/"
        if ip_address and ip_address not in ["127.0.0.1", "localhost", "::1"]:
            url = f"https://ipapi.co/{ip_address}/json/"
        
        response = requests.get(url, timeout=10)
        if response.status_code == 200:
            data = response.json()
            return {
                "city": data.get("city", "Unknown"),
                "country": data.get("country_name", "Unknown"),
                "country_code": data.get("country_code", ""),
                "lat": data.get("latitude", 0.0),
                "lon": data.get("longitude", 0.0),
                "ip": data.get("ip", ip_address or "Unknown")
            }
        return {"error": "Failed to get location"}
    except Exception as e:
        return {"error": str(e)}


def get_current_weather(lat: float, lon: float):
    """Fetch current weather data for given coordinates with caching"""
    if not OPENWEATHERMAP_API_KEY:
        return {"error": "API key not configured"}
    
    cache_key = f"current:{lat}:{lon}"
    cached = _get_from_cache(cache_key)
    if cached:
        return cached
    
    try:
        url = f"https://api.openweathermap.org/data/2.5/weather?lat={lat}&lon={lon}&appid={OPENWEATHERMAP_API_KEY}&units=metric"
        response = requests.get(url, timeout=10)
        data = response.json()
        _set_to_cache(cache_key, data)
        return data
    except Exception as e:
        return {"error": str(e)}


def get_weather_forecast(lat: float, lon: float):
    """Fetch weather forecast data for given coordinates with caching"""
    if not OPENWEATHERMAP_API_KEY:
        return {"error": "API key not configured"}
    
    cache_key = f"forecast:{lat}:{lon}"
    cached = _get_from_cache(cache_key)
    if cached:
        return cached
    
    try:
        url = f"https://api.openweathermap.org/data/2.5/forecast?lat={lat}&lon={lon}&appid={OPENWEATHERMAP_API_KEY}&units=metric"
        response = requests.get(url, timeout=10)
        data = response.json()
        _set_to_cache(cache_key, data)
        return data
    except Exception as e:
        return {"error": str(e)}


def get_live_rainfall(lat: float, lon: float) -> Dict[str, Any]:
    """Estimate live rainfall for the next 24h from OpenWeather current + forecast.

    Returns a daily-total estimate (mm) suitable for the flood model's
    ``rainfall_mm`` feature, plus supporting live observations.
    """
    current = get_current_weather(lat, lon)
    forecast = get_weather_forecast(lat, lon)

    rain_last_hour = 0.0
    temperature_c = None
    humidity = None
    description = None
    current_ok = isinstance(current, dict) and "error" not in current and "main" in current

    if current_ok:
        rain = current.get("rain") or {}
        if isinstance(rain, dict):
            rain_last_hour = float(rain.get("1h") or rain.get("3h") or 0.0)
        main = current.get("main") or {}
        temperature_c = main.get("temp")
        humidity = main.get("humidity")
        weather_items = current.get("weather") or []
        if weather_items:
            description = weather_items[0].get("description")

    forecast_mm = 0.0
    forecast_ok = isinstance(forecast, dict) and "error" not in forecast
    if forecast_ok:
        for entry in (forecast.get("list") or [])[:8]:  # next ~24h in 3h buckets
            rain = entry.get("rain") or {}
            if isinstance(rain, dict):
                forecast_mm += float(rain.get("3h") or 0.0)

    daily_mm = round(rain_last_hour + forecast_mm, 2)
    available = bool(current_ok or forecast_ok or daily_mm > 0)

    return {
        "available": available,
        "rainfall_mm": daily_mm,
        "rain_last_hour_mm": round(rain_last_hour, 2),
        "forecast_24h_mm": round(forecast_mm, 2),
        "temperature_c": temperature_c,
        "humidity": humidity,
        "description": description,
        "source": "OpenWeatherMap",
        "fetched_at": datetime.utcnow().isoformat() + "Z",
    }


def get_pakistan_cities_weather():
    """Fetch live weather data for major Pakistan cities"""
    results = []
    for city in PAKISTAN_CITIES:
        weather_data = get_current_weather(city["lat"], city["lng"])
        if "error" not in weather_data and "main" in weather_data:
            results.append({
                "name": weather_data.get("name", city["name"]),
                "province": city["province"],
                "lat": city["lat"],
                "lon": city["lng"],
                "temperature": weather_data["main"].get("temp", 0),
                "condition": weather_data["weather"][0].get("main", "Unknown") if weather_data.get("weather") else "Unknown",
                "humidity": weather_data["main"].get("humidity", 0),
                "wind_speed": round(weather_data["wind"].get("speed", 0) * 3.6, 1)  # m/s to km/h
            })
        if len(results) >= 30:  # Limit to top 30 cities to avoid too many API calls
            break
    return results


def geocode_city(city_name: str):
    """Resolve a city name to coordinates with the OpenWeather geocoding API.

    Used as a last resort for places missing from the local city catalog.
    Returns {'name', 'lat', 'lon'} or None. Cached for the usual TTL.
    """
    if not OPENWEATHERMAP_API_KEY:
        return None
    query = str(city_name or "").split(",")[0].strip()
    if not query:
        return None
    cache_key = f"geocode:{query.lower()}"
    cached = _get_from_cache(cache_key)
    if cached is not None:
        return cached
    try:
        response = requests.get(
            "https://api.openweathermap.org/geo/1.0/direct",
            params={"q": f"{query},PK", "limit": 5, "appid": OPENWEATHERMAP_API_KEY},
            timeout=10,
        )
        data = response.json()
    except Exception:
        return None
    if not isinstance(data, list) or not data:
        return None
    best = data[0]
    try:
        result = {"name": best.get("name") or query, "lat": float(best["lat"]), "lon": float(best["lon"])}
    except (KeyError, TypeError, ValueError):
        return None
    _set_to_cache(cache_key, result)
    return result


def search_city_weather(city_name: str):
    """Search weather and forecast for a Pakistan city"""
    city = find_pakistan_city(city_name)
    if not city:
        return {"error": "City not found in Pakistan"}
    
    current_weather = get_current_weather(city["lat"], city["lng"])
    forecast = get_weather_forecast(city["lat"], city["lng"])
    
    return {
        "city": city,
        "current": current_weather,
        "forecast": forecast
    }


def autocomplete_cities(query: str):
    """Autocomplete cities search"""
    return search_pakistan_cities(query, limit=15)


def get_my_location_weather(ip_address: Optional[str] = None):
    """Get weather for user's detected location"""
    location = get_location_from_ip(ip_address)
    if "error" in location:
        # Fallback to Karachi if location detection fails
        location = {
            "city": "Karachi",
            "country": "Pakistan",
            "lat": 24.8607,
            "lon": 67.0011
        }
    
    current = get_current_weather(location["lat"], location["lon"])
    forecast = get_weather_forecast(location["lat"], location["lon"])
    
    return {
        "location": location,
        "current": current,
        "forecast": forecast
    }


def is_api_key_configured() -> bool:
    """Report only whether the server-side API key is configured."""
    return bool(OPENWEATHERMAP_API_KEY)
