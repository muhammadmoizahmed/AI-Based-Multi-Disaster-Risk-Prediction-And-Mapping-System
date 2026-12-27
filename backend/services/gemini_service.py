"""
Gemini-powered chat service for disaster management assistance.

The service first applies a local NLP scope check. Only in-scope messages are
sent to the configured short-flash model. Real model outputs (weather, flood
and earthquake data) are attached to the prompt so answers are based on the
application data rather than invented values.
"""
import logging
import os
import requests
from typing import Dict, List, Optional
from dotenv import load_dotenv

from services.chat_nlp import (
    analyze_message,
    fallback_intro,
    find_city,
    format_context,
    format_flood,
    format_history,
    format_earthquake,
    format_weather,
    help_response,
    localize_data_text,
    out_of_scope_response,
)

load_dotenv(os.path.join(os.path.dirname(__file__), '..', '..', '.env'))

logger = logging.getLogger("disasterguard.chat")

GEMINI_API_KEY = os.getenv('gemini_key', '')

# Low-cost models tried in order. Free-tier quota is tracked per model, so a
# fallback chain keeps the assistant working when one model's daily limit is
# exhausted. Override with gemini_model=a,b,c in .env.
GEMINI_MODEL_CHAIN = [
    model.strip()
    for model in os.getenv('gemini_model', '').split(',')
    if model.strip()
] or [
    'gemini-3.1-flash-lite',
    'gemini-flash-lite-latest',
    'gemini-2.5-flash-lite',
]

SYSTEM_PROMPT = """You are the DisasterGuard disaster and safety assistant for Pakistan.
Answer only about natural disasters (floods, earthquakes, wildfires, cyclones, landslides, droughts, heatwaves, tsunamis), weather and forecasts for Pakistan, emergency preparedness, safety, first aid, emergency contacts, historical disaster data, and using the DisasterGuard app.
Do not answer general chat, jokes, politics, unrelated topics, or personal questions.
Answer the user's question directly and briefly first, then add the supporting numbers. Use simple, everyday words and short sentences. Use only the verified data supplied in the prompt. Do not invent numbers.
You can answer about any city in Pakistan; never say you are limited to one city. When data for several cities is supplied, list each city briefly.
Respond in the same language as the user's last message. Support English, Urdu, Roman Urdu, Hindi, Spanish, French, Arabic, Chinese, and similar languages.
Do not mention any model or provider name.
If the user's question is outside the scope above, politely refuse in the same language."""


def _load_city_data(analysis: Dict) -> Dict:
    """Collect real weather/flood/earthquake data for the detected city."""
    context: Dict = {}
    city = analysis.get("city")
    if not city:
        return context

    city_name = city.get("name", "")

    intents = analysis.get("intents", [])
    if "weather" in intents:
        try:
            from services.weather_service import search_city_weather

            data = search_city_weather(city_name)
            if not data.get("error"):
                context["weather"] = format_weather(data)
        except Exception:
            # Weather services may be unavailable; the chat remains usable.
            pass

    generic_risk = (
        "disaster" in intents
        and "city" in intents
        and not ({"flood", "earthquake", "wildfire"} & set(intents))
    )

    if "flood" in intents or generic_risk:
        try:
            from services.flood_lstm_service import predict_by_city

            data = predict_by_city(city_name)
            if data.get("success"):
                context["flood"] = format_flood(data)
        except Exception:
            pass

    if "earthquake" in intents or generic_risk:
        try:
            from services.earthquake_service import city_risk_auto

            data = city_risk_auto(city_name, live=False)
            if data.get("success"):
                context["earthquake"] = format_earthquake(data)
        except Exception:
            pass

    if "wildfire" in intents:
        context["wildfire"] = "Wildfire data is not available in this deployment."

    return context


def _load_overview_data(intents: List[str]) -> Dict:
    """Collect top historical overview data when no city is mentioned."""
    context: Dict = {}
    if "flood" in intents or "earthquake" in intents:
        try:
            from services.flood_lstm_service import overview as flood_overview
            from services.earthquake_service import overview as earthquake_overview

            if "flood" in intents:
                data = flood_overview(limit=5)
                cities = data.get("cities", [])[:5]
                if cities:
                    context["overview"] = "Top flood-risk cities: " + ", ".join(
                        "{} ({:.1f}%, {})".format(
                            item.get("city", ""),
                            (item.get("probability") or 0.0) * 100.0,
                            item.get("risk_level", ""),
                        )
                        for item in cities
                    )
            if "earthquake" in intents:
                data = earthquake_overview(limit=5)
                recent = data.get("recent_events", [])[:5]
                if recent:
                    context["overview"] = "Recent earthquake activity: " + ", ".join(
                        "{} (M{}).".format(
                            item.get("city", "National"),
                            "{:.1f}".format(item.get("magnitude", 0.0) or 0.0),
                        )
                        for item in recent
                    )
        except Exception:
            pass
    return context


MAJOR_CITIES = [
    "Karachi", "Lahore", "Islamabad", "Rawalpindi", "Peshawar",
    "Quetta", "Multan", "Faisalabad",
]


def _load_all_cities_weather() -> str:
    """Fetch current weather for all project cities in parallel."""
    from concurrent.futures import ThreadPoolExecutor

    from services.weather_service import get_current_weather

    targets = []
    try:
        # The flood dataset defines the project's city list (19 cities) with
        # coordinates, so every city the app knows about is covered.
        from services.flood_lstm_service import list_cities

        for item in list_cities().get("cities", []):
            name = item.get("city")
            lat = item.get("latitude")
            lon = item.get("longitude")
            if name and lat is not None and lon is not None:
                targets.append((str(name), float(lat), float(lon)))
    except Exception:
        targets = []

    if not targets:
        from utils.helpers import find_pakistan_city

        for city_name in MAJOR_CITIES:
            city = find_pakistan_city(city_name)
            if city:
                targets.append((city["name"], city["lat"], city["lng"]))

    def fetch(target) -> Optional[str]:
        name, lat, lon = target
        try:
            data = get_current_weather(lat, lon)
            if data.get("error") or "main" not in data:
                return None
            main = data.get("main") or {}
            weather = (data.get("weather") or [{}])[0]
            wind = ((data.get("wind") or {}).get("speed") or 0) * 3.6
            return "{}: {:.0f}C, {}, humidity {}%, wind {:.0f} km/h".format(
                name,
                main.get("temp", 0),
                weather.get("main", "Unknown"),
                main.get("humidity", 0),
                wind,
            )
        except Exception:
            return None

    with ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(fetch, targets))
    return "; ".join(item for item in results if item)


def build_context(message: str, analysis: Dict) -> Dict:
    """Build a real-data context for an in-scope chat message."""
    context = _load_city_data(analysis)
    city = analysis.get("city")
    if city:
        context["city"] = city.get("name", "")
    intents = analysis.get("intents", [])
    if "all_cities" in intents:
        all_cities = _load_all_cities_weather()
        if all_cities:
            context["all_cities"] = all_cities
    if not analysis.get("city"):
        context.update(_load_overview_data(intents))
    if "wildfire" in intents:
        context.setdefault("wildfire", "Wildfire data is not available in this deployment.")
    return context


def _fallback_response(context: Dict, language: str = "en") -> str:
    """Deterministic response used when the remote model is unavailable."""
    available = []
    if context.get("weather"):
        available.append("Weather: " + str(context["weather"]))
    if context.get("all_cities"):
        available.append("Weather across cities: " + str(context["all_cities"]))
    if context.get("flood"):
        available.append("Flood risk: " + str(context["flood"]))
    if context.get("earthquake"):
        available.append("Earthquake risk: " + str(context["earthquake"]))
    if context.get("wildfire"):
        available.append("Wildfire data: " + str(context["wildfire"]))
    if context.get("overview"):
        available.append("Overview: " + str(context["overview"]))
    if available and context.get("city"):
        available.insert(0, "City: " + str(context["city"]))
    if not available:
        return help_response(language)
    data_text = localize_data_text(" ".join(available), language)
    return fallback_intro(language) + " " + data_text


def get_ai_response(
    message: str,
    history: Optional[List[Dict]] = None,
    default_city: Optional[str] = None,
    user_name: Optional[str] = None,
) -> Dict:
    """Return a chat response for *message*.

    Out-of-scope messages are refused locally. In-scope messages are enriched
    with real application data and sent to the configured short-flash model.
    *default_city* is the city selected in the app, used when the message does
    not name one.
    """
    analysis = analyze_message(message)
    if not analysis.get("in_domain"):
        return {"response": out_of_scope_response(analysis)}

    # Carry topic and city over from recent turns so follow-ups such as
    # "and what about Lahore?" stay useful without repeating the subject.
    if history:
        history_text_all = " ".join(
            str(turn.get("content") or turn.get("message") or "")
            for turn in history[-10:]
        )
        history_analysis = analyze_message(history_text_all)
        if not analysis.get("city") and history_analysis.get("city"):
            analysis["city"] = history_analysis["city"]
            if "city" not in analysis["intents"]:
                analysis["intents"].append("city")
        if not ({"flood", "earthquake", "weather", "wildfire", "disaster"} & set(analysis["intents"])):
            for intent in history_analysis.get("intents", []):
                if intent in ("flood", "earthquake", "weather", "wildfire", "disaster"):
                    analysis["intents"].append(intent)

    # Fall back to the city selected in the app when neither the message nor
    # its recent history names a city (unless the user asked about all cities).
    # A generic weather question with no city uses Islamabad so the answer
    # always includes live weather data instead of "no real-time data".
    if not analysis.get("city") and "all_cities" not in analysis.get("intents", []):
        city_info = find_city(default_city or "")
        if city_info is None and "weather" in analysis.get("intents", []):
            city_info = find_city("Islamabad")
        if city_info:
            analysis["city"] = city_info
            if "city" not in analysis["intents"]:
                analysis["intents"].append("city")

    language = analysis.get("language", "en")
    context = build_context(message, analysis)
    history_text = format_history(history or [])

    prompt_parts = [SYSTEM_PROMPT]
    if user_name:
        prompt_parts.append(f"Signed-in user: {user_name}. Address them by name when natural.")
    context_block = format_context(context)
    if context_block:
        prompt_parts.append(context_block)
    if history_text:
        prompt_parts.append(history_text)
    prompt_parts.append("User question: " + message)
    prompt = "\n\n".join(prompt_parts)

    if not GEMINI_API_KEY:
        return {"response": _fallback_response(context, language)}

    request_body = {
        "contents": [
            {
                "role": "user",
                "parts": [{"text": prompt}],
            }
        ],
        "generationConfig": {
            "temperature": 0.2,
            "topK": 20,
            "topP": 0.95,
            "maxOutputTokens": 2048,
        },
    }

    headers = {
        "Content-Type": "application/json",
        "x-goog-api-key": GEMINI_API_KEY,
    }

    last_error = None
    for model_name in GEMINI_MODEL_CHAIN:
        gemini_url = (
            "https://generativelanguage.googleapis.com/v1beta/models/"
            + model_name
            + ":generateContent"
        )
        try:
            response = requests.post(gemini_url, json=request_body, headers=headers, timeout=20)
            response.raise_for_status()
            response_json = response.json()
        except Exception as exc:  # noqa: BLE001
            last_error = exc
            logger.error("Chat model %s failed: %s", model_name, type(exc).__name__)
            continue

        candidates = response_json.get("candidates") or []
        if not candidates:
            continue

        for part in candidates[0].get("content", {}).get("parts", []):
            if part.get("text"):
                return {"response": part["text"]}

    if last_error is not None:
        logger.error("All chat models failed; last error: %s", type(last_error).__name__)
    return {"response": _fallback_response(context, language)}
