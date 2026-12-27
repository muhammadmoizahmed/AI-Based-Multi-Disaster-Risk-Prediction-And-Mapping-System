"""
Weather routes for fetching real-time and forecast data
"""
from fastapi import APIRouter, Request

from services.weather_service import (
    get_current_weather,
    get_weather_forecast,
    is_api_key_configured,
    get_pakistan_cities_weather,
    search_city_weather,
    autocomplete_cities,
    get_my_location_weather,
    get_client_ip,
    get_location_from_ip
)


router = APIRouter(prefix="/api/weather", tags=["Weather"])


@router.get("/config")
async def weather_config():
    """Safe config flag only — never expose the server-side API key."""
    return {"configured": is_api_key_configured()}


@router.get("/current")
async def current_weather(lat: float, lon: float):
    return get_current_weather(lat, lon)


@router.get("/forecast")
async def weather_forecast(lat: float, lon: float):
    return get_weather_forecast(lat, lon)


@router.get("/my-location")
async def my_location_weather(request: Request):
    """Get weather for user's detected location based on IP"""
    ip_address = get_client_ip(request)
    return get_my_location_weather(ip_address)


@router.get("/ip-location")
async def ip_location(request: Request):
    """Lightweight IP-based location guess (used when geolocation is denied)."""
    location = get_location_from_ip(get_client_ip(request))
    if "error" in location:
        location = {
            "city": "Islamabad",
            "country": "Pakistan",
            "country_code": "PK",
            "lat": 33.6844,
            "lon": 73.0479,
            "source": "fallback"
        }
    return {"location": location}


@router.get("/pakistan-cities")
async def pakistan_cities_weather():
    """Get weather data for major Pakistan cities"""
    return {"cities": get_pakistan_cities_weather()}


@router.get("/search")
async def search_weather(city: str):
    """Search weather and forecast for a Pakistan city"""
    return search_city_weather(city)


@router.get("/autocomplete")
async def autocomplete_city_search(query: str):
    """Autocomplete search for Pakistan cities"""
    return {"suggestions": autocomplete_cities(query)}
