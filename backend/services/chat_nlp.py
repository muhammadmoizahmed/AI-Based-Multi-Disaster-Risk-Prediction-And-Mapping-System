"""Lexicon-based NLP scoping and real-data context helpers for the chat service.

The helpers intentionally avoid external NLP dependencies so the backend runs
on Python 3.9. Domain membership is decided from a fixed disaster/safety
lexicon plus Pakistan city detection; anything outside that scope is refused
without calling the remote model.
"""
import re
import unicodedata
from typing import Dict, List, Optional

from utils.helpers import PAKISTAN_CITIES

DISASTER_TERMS = [
    "flood", "flooding", "flooded", "deluge", "waterlogging", "rainfall",
    "monsoon", "river", "rivers", "dam", "levee", "landslide", "landslides",
    "mudslide", "drought", "wildfire", "wildfires", "forest fire", "bushfire",
    "earthquake", "earthquakes", "quake", "quakes", "seismic", "tremors",
    "cyclone", "cyclones", "hurricane", "hurricanes", "typhoon", "typhoons",
    "tornado", "tornadoes", "tsunami", "avalanche", "avalanches", "heatwave",
    "heatwaves", "heat wave", "fire", "fires", "emergency", "emergencies",
    "rescue", "evacuation", "evacuations", "shelter", "shelters",
    "first aid", "preparedness", "preparation", "warning", "warnings",
    "alert", "alerts", "injured", "injuries", "trapped", "bleeding",
    "burns", "help", "prepare", "risk", "risks", "safe", "safety",
    "danger", "dangerous", "hazard", "hazards",
]

WEATHER_TERMS = [
    "weather", "forecast", "temperature", "temperatures", "humidity", "wind",
    "winds", "rain", "rains", "clouds", "sunny", "rainy", "snow", "storms",
    "thunder", "lightning", "fog", "smog", "heat", "cold", "climate",
    "conditions", "tomorrow", "today", "this week",
    "wather", "weathr", "wheather", "wether", "whather", "temprature",
    "tempreature", "forcast", "forecst", "humidty", "humidy",
]

FLOOD_TERMS = [
    "flood", "flooding", "flooded", "deluge", "waterlogging", "monsoon",
    "river", "dam", "سیلاب", "बाढ़",
]

EARTHQUAKE_TERMS = [
    "earthquake", "earthquakes", "quake", "quakes", "seismic", "tremor",
    "tremors", "زلزلہ", "भूकंप",
]

WILDFIRE_TERMS = [
    "wildfire", "wildfires", "forest fire", "bushfire", "جنگل کی آگ",
]

# Urdu (Arabic script) and Hindi (Devanagari) disaster/safety vocabulary so
# in-scope questions are recognized in the languages most used in Pakistan.
URDU_DISASTER_TERMS = [
    "سیلاب", "زلزلہ", "آگ", "جنگل", "خشک سالی", "طوفان", "سونامی",
    "ہنگامی", "امداد", "بچاؤ", "پناہ", "زخمی", "چوٹ", "مدد", "انخلا",
    "خطرہ", "آفت", "قدرتی آفت", "بچت", "احتیاط", "محفوظ", "حفاظت",
]

URDU_WEATHER_TERMS = [
    "موسم", "درجہ حرارت", "بارش", "ہوا", "گرمی", "سردی", "بادل",
    "پیش گوئی", "دھند", "طوفانی",
]

HINDI_DISASTER_TERMS = [
    "बाढ़", "भूकंप", "आग", "आपदा", "आपातकाल", "बचाव", "मदद", "तूफान",
    "चक्रवात", "सुनामी", "ज़ख्मी", "निकासी", "खतरा", "सुरक्षित", "सुरक्षा",
]

HINDI_WEATHER_TERMS = [
    "मौसम", "तापमान", "बारिश", "हवा", "गर्मी", "सर्दी", "पूर्वानुमान",
    "बादल", "धुंध",
]

DISASTER_TERMS = DISASTER_TERMS + URDU_DISASTER_TERMS + HINDI_DISASTER_TERMS
WEATHER_TERMS = WEATHER_TERMS + URDU_WEATHER_TERMS + HINDI_WEATHER_TERMS

# Local-language spellings of major city names mapped to the English names
# used by the weather/flood/earthquake services.
CITY_ALIASES = {
    "کراچی": "Karachi",
    "لاہور": "Lahore",
    "اسلام آباد": "Islamabad",
    "راولپنڈی": "Rawalpindi",
    "پشاور": "Peshawar",
    "کوئٹہ": "Quetta",
    "ملتان": "Multan",
    "فیصل آباد": "Faisalabad",
    "حیدرآباد": "Hyderabad",
    "سکھر": "Sukkur",
    "گوجرانوالہ": "Gujranwala",
    "سیالکوٹ": "Sialkot",
    "ایبٹ آباد": "Abbottabad",
    "گلگت": "Gilgit",
    "مظفرآباد": "Muzaffarabad",
    "بہاولپور": "Bahawalpur",
    "لاڑکانہ": "Larkana",
    "رحیم یار خان": "Rahim Yar Khan",
    "گوادر": "Gwadar",
    "مردان": "Mardan",
    "कराची": "Karachi",
    "लाहौर": "Lahore",
    "इस्लामाबाद": "Islamabad",
    "रावलपिंडी": "Rawalpindi",
    "पेशावर": "Peshawar",
    "क्वेटा": "Quetta",
    "मुल्तान": "Multan",
    "हैदराबाद": "Hyderabad",
    "फैसलाबाद": "Faisalabad",
    "गुजरांवाला": "Gujranwala",
    "सियालकोट": "Sialkot",
}

OUT_OF_SCOPE_TERMS = [
    "joke", "funny", "movie", "song", "sports", "politics", "stock market",
    "crypto", "dating", "recipe", "code", "programming", "book", "game",
    "shopping", "celebrity", "meaning of life", "homework", "assignment",
    "essay", "poem", "weather in texas", "news about", "how to hack",
]

GREETING_TERMS = [
    "hello", "hi", "hey", "hii", "good morning", "good afternoon",
    "good evening", "namaste", "salam", "assalam", "ola", "oye",
    "السلام", "مرحبا", "hola", "bonjour", "ciao", "shalom",
]

HELP_TERMS = [
    "help", "what can you do", "how do you work", "how to use",
    "how to install", "what is this", "what can this do", "who are you",
    "what do you do", "support", "assist",
    "آپ کون ہیں", "تم کون ہو", "کیا کر سکتے ہو",
]

ALL_CITIES_TERMS = [
    "all cities", "all city", "every city", "all pakistan", "across pakistan",
    "sab cities", "sari cities", "saari cities", "sab city", "tamam cities",
    "تمام شہر", "سب شہر", "سارے شہر", "सभी शहर", "सारे शहर",
]

OUT_OF_SCOPE_RESPONSES = {
    "en": "This question is outside the DisasterGuard disaster and safety scope. I can help with flood, earthquake, weather, safety, and emergency information for Pakistan.",
    "ur": "یہ سوال DisasterGuard کے آفت اور حفاظت کے دائرے سے باہر ہے۔ میں پاکستان میں سیلاب، زلزلہ، موسم، حفاظت اور امداد معلومات میں مدد کر سکتا ہوں۔",
    "hi": "यह सवाल DisasterGuard के आपदा और सुरक्षा क्षेत्र के बाहर है। मैं पाकिस्तान में बाढ़, भूकंप, मौसम, सुरक्षा और आपात सहायता में मदद कर सकता हूँ।",
    "es": "Esta pregunta está fuera del ámbito de DisasterGuard: desastres y seguridad. Puedo ayudar con inundaciones, terremotos, clima, seguridad y emergencias en Pakistán.",
    "fr": "Cette question est hors du périmètre de DisasterGuard : catastrophes et sécurité. Je peux aider pour les inondations, séismes, météo, sécurité et urgence au Pakistan.",
    "ar": "هذا السؤال خارج نطاق DisasterGuard: الكوارث والأمان. يمكنني المساعدة في الفيضانات والأزمات الجوية وأمن الطوارئ في باكستان.",
    "zh": "这个问题超出DisasterGuard的灾害与安全范围。我可以帮助您获取巴基ستان的洪水、地震、天气、安全和紧急信息。",
}


def normalize_text(text: str) -> str:
    """Normalize Unicode for keyword matching without changing meaning."""
    text = unicodedata.normalize("NFKC", text)
    text = text.lower()
    # Remove common Arabic diacritics and zero-width joiners.
    text = re.sub(r"[\u064B-\u065F\u0670\u200C\u200D]", "", text)
    return text


def contains_term(text: str, term: str) -> bool:
    """Return True when *term* appears as a word/phrase (or as a script substring)."""
    haystack = text.lower()
    needle = term.lower()
    if term.isascii():
        if re.search(r"\b" + re.escape(term) + r"\b", haystack):
            return True
        # Allow punctuation-adjacent matches such as "flooding!" without
        # matching inside unrelated words (for example "hi" in "Karachi").
        compact = re.sub(r"[^a-z0-9\s]", " ", haystack)
        return re.search(r"\b" + re.escape(needle) + r"\b", compact) is not None
    return needle in haystack


def contains_any(text: str, terms: List[str]) -> bool:
    return any(contains_term(text, term) for term in terms)


def detect_language(text: str) -> str:
    """Return a coarse language code for localized refusals."""
    if re.search(r"[\u0600-\u06FF]", text):
        if any(term in text for term in ["چه", "کجړه", "څه", "څنګه", "ستای", "هستی"]):
            return "ps"
        if any(term in text for term in ["جڏهن", "سجڻ", "ڇو", "ٻوڏ"]):
            return "sd"
        # Letters unique to Urdu (or nearly so) settle the script question.
        if re.search(r"[\u0679\u0688\u0691\u06BA\u06BE\u06D2\u06C1\u06C3]", text):
            return "ur"
        if any(
            term in text
            for term in [
                "کیا", "کی", "ہے", "ہیں", "کا", "کے", "میں", "سے", "کہ",
                "نہ", "مجھے", "آپ", "کون", "کیسا", "کیسے", "کہاں", "کتنا",
                "کیوں",
            ]
        ):
            return "ur"
        return "ar"
    if re.search(r"[\u0900-\u097F]", text):
        return "hi"
    if re.search(r"[\u0980-\u09FF]", text):
        return "bn"
    if re.search(r"[\u0A00-\u0A7F]", text):
        return "pa"
    if re.search(r"[\u4e00-\u9fff]", text):
        return "zh"
    if re.search(r"[\u0400-\u04FF]", text):
        return "ru"
    roman_urdu_tokens = ["کیا", "کی", "ہے", "کا", "کے", "میں", "سے", "کہ", "نہ", "مجھے"]
    if any(term in text for term in roman_urdu_tokens) and not any(
        term in text for term in ["the", "a", "is", "are"]
    ):
        return "ur"
    return "en"


def extract_city(text: str) -> Optional[Dict]:
    """Extract the first known Pakistan city from *text*."""
    lowered = text.lower()
    for city in PAKISTAN_CITIES:
        name = city.get("name", "")
        if name.lower() in lowered:
            return city
    for alias, english_name in CITY_ALIASES.items():
        if alias in text:
            for city in PAKISTAN_CITIES:
                if city.get("name", "").lower() == english_name.lower():
                    return city
    return None


def find_city(name: str) -> Optional[Dict]:
    """Resolve a city name (English, Urdu or Hindi spelling) to city data."""
    if not name:
        return None
    cleaned = str(name).strip()
    if not cleaned:
        return None
    lowered = cleaned.lower()
    for city in PAKISTAN_CITIES:
        if city.get("name", "").lower() == lowered:
            return city
    for alias, english_name in CITY_ALIASES.items():
        if alias == cleaned:
            for city in PAKISTAN_CITIES:
                if city.get("name", "").lower() == english_name.lower():
                    return city
    for city in PAKISTAN_CITIES:
        city_name = city.get("name", "").lower()
        if city_name and (city_name in lowered or lowered in city_name):
            return city
    return None


def analyze_message(message: str) -> Dict:
    """Classify a chat message for domain restriction and intent extraction."""
    text = message.strip()
    if not text:
        return {"in_domain": False, "intents": [], "city": None, "language": "en"}

    if contains_any(text, OUT_OF_SCOPE_TERMS):
        return {
            "in_domain": False,
            "intents": ["out_of_scope"],
            "city": None,
            "language": detect_language(text),
        }

    intents: List[str] = []
    if contains_any(text, DISASTER_TERMS):
        intents.append("disaster")
    if contains_any(text, WEATHER_TERMS):
        intents.append("weather")
    if contains_any(text, DISASTER_TERMS) and not contains_any(text, WEATHER_TERMS):
        intents.append("disaster_detail")
    if contains_any(text, FLOOD_TERMS):
        intents.append("flood")
    if contains_any(text, EARTHQUAKE_TERMS):
        intents.append("earthquake")
    if contains_any(text, WILDFIRE_TERMS):
        intents.append("wildfire")
    if contains_any(text, ALL_CITIES_TERMS):
        intents.append("all_cities")

    city = extract_city(text)
    if city is not None:
        intents.append("city")

    if contains_any(text, GREETING_TERMS):
        intents.append("greeting")
    if contains_any(text, HELP_TERMS):
        intents.append("help")

    in_domain = bool(intents)
    return {
        "in_domain": in_domain,
        "intents": intents,
        "city": city,
        "language": detect_language(text),
    }


def out_of_scope_response(analysis: Dict) -> str:
    language = analysis.get("language", "en") if analysis.get("in_domain") is False else "en"
    if language not in OUT_OF_SCOPE_RESPONSES:
        language = "en"
    return OUT_OF_SCOPE_RESPONSES[language]


FALLBACK_INTROS = {
    "en": "Here is the available data:",
    "ur": "\u06cc\u06c1 \u062f\u0633\u062a\u06cc\u0627\u0628 \u0688\u06cc\u0679\u0627 \u06c1\u06d2:",
    "hi": "\u092f\u0939 \u0909\u092a\u0932\u092c\u094d\u0927 \u0921\u0947\u091f\u093e \u0939\u0948:",
    "ar": "\u0647\u0630\u0647 \u0647\u064a \u0627\u0644\u0628\u064a\u0627\u0646\u0627\u062a \u0627\u0644\u0645\u062a\u0627\u062d\u0629:",
    "es": "Estos son los datos disponibles:",
    "fr": "Voici les donn\u00e9es disponibles :",
    "zh": "\u4ee5\u4e0b\u662f\u53ef\u7528\u6570\u636e\uff1a",
    "ru": "\u0414\u043e\u0441\u0442\u0443\u043f\u043d\u044b\u0435 \u0434\u0430\u043d\u043d\u044b\u0435:",
    "bn": "\u0989\u09aa\u09b2\u09ac\u09cd\u09a7 \u09a4\u09a5\u09cd\u09af:",
}

HELP_RESPONSES = {
    "en": "I can help with disaster safety questions for Pakistan. Please ask about floods, earthquakes, weather, or emergency preparedness.",
    "ur": "\u0645\u06cc\u06ba \u067e\u0627\u06a9\u0633\u062a\u0627\u0646 \u0645\u06cc\u06ba \u0622\u0641\u062a \u0627\u0648\u0631 \u062d\u0641\u0627\u0638\u062a \u0633\u06d2 \u0645\u062a\u0639\u0644\u0642 \u0633\u0648\u0627\u0644\u0627\u062a \u0645\u06cc\u06ba \u0645\u062f\u062f \u06a9\u0631 \u0633\u06a9\u062a\u0627 \u06c1\u0648\u06ba\u06d4 \u0633\u06cc\u0644\u0627\u0628\u060c \u0632\u0644\u0632\u0644\u06c1\u060c \u0645\u0648\u0633\u0645 \u06cc\u0627 \u06c1\u0646\u06af\u0627\u0645\u06cc \u062a\u06cc\u0627\u0631\u06cc \u06a9\u06d2 \u0628\u0627\u0631\u06d2 \u0645\u06cc\u06ba \u067e\u0648\u0686\u06be\u06cc\u06ba\u06d4",
    "hi": "\u092e\u0948\u0902 \u092a\u093e\u0915\u093f\u0938\u094d\u0924\u093e\u0928 \u092e\u0947\u0902 \u0906\u092a\u0926\u093e \u0938\u0941\u0930\u0915\u094d\u0937\u093e \u0938\u0947 \u091c\u0941\u0921\u093c\u0947 \u0938\u0935\u093e\u0932\u094b\u0902 \u092e\u0947\u0902 \u092e\u0926\u0926 \u0915\u0930 \u0938\u0915\u0924\u093e \u0939\u0942\u0901\u0964 \u092c\u093e\u0922\u093c, \u092d\u0942\u0915\u0902\u092a, \u092e\u094c\u0938\u092e \u092f\u093e \u0906\u092a\u093e\u0924 \u0924\u0948\u092f\u093e\u0930\u0940 \u0915\u0947 \u092c\u093e\u0930\u0947 \u092e\u0947\u0902 \u092a\u0942\u091b\u0947\u0902\u0964",
    "ar": "\u064a\u0645\u0643\u0646\u0646\u064a \u0627\u0644\u0645\u0633\u0627\u0639\u062f\u0629 \u0641\u064a \u0623\u0633\u0626\u0644\u0629 \u0627\u0644\u0633\u0644\u0627\u0645\u0629 \u0645\u0646 \u0627\u0644\u0643\u0648\u0627\u0631\u062b \u0641\u064a \u0628\u0627\u0643\u0633\u062a\u0627\u0646. \u0627\u0633\u0623\u0644 \u0639\u0646 \u0627\u0644\u0641\u064a\u0636\u0627\u0646\u0627\u062a \u0623\u0648 \u0627\u0644\u0632\u0644\u0627\u0632\u0644 \u0623\u0648 \u0627\u0644\u0637\u0642\u0633 \u0623\u0648 \u0627\u0644\u0627\u0633\u062a\u0639\u062f\u0627\u062f \u0644\u0644\u0637\u0648\u0627\u0631\u0626.",
}

GENERIC_HELP_EN = HELP_RESPONSES["en"]

# Label translations applied to deterministic data replies when the remote
# model is unavailable, so the answer still matches the user's language.
LOCALIZED_LABELS = {
    "ur": [
        ("City:", "\u0634\u06c1\u0631:"),
        ("Wildfire data is not available in this deployment.",
         "\u0627\u0633 \u0688\u067e\u0644\u0627\u0626\u0645\u0646\u0679 \u0645\u06cc\u06ba \u062c\u0646\u06af\u0644 \u06a9\u06cc \u0622\u06af \u06a9\u0627 \u0688\u06cc\u0679\u0627 \u062f\u0633\u062a\u06cc\u0627\u0628 \u0646\u06c1\u06cc\u06ba \u06c1\u06d2\u06d4"),
        ("Weather data is unavailable for this city.",
         "\u0627\u0633 \u0634\u06c1\u0631 \u06a9\u06d2 \u0644\u06cc\u06d2 \u0645\u0648\u0633\u0645 \u06a9\u0627 \u0688\u06cc\u0679\u0627 \u062f\u0633\u062a\u06cc\u0627\u0628 \u0646\u06c1\u06cc\u06ba \u06c1\u06d2\u06d4"),
        ("Flood risk data is unavailable for this city.",
         "\u0627\u0633 \u0634\u06c1\u0631 \u06a9\u06d2 \u0644\u06cc\u06d2 \u0633\u06cc\u0644\u0627\u0628 \u06a9\u06d2 \u062e\u0637\u0631\u06d2 \u06a9\u0627 \u0688\u06cc\u0679\u0627 \u062f\u0633\u062a\u06cc\u0627\u0628 \u0646\u06c1\u06cc\u06ba \u06c1\u06d2\u06d4"),
        ("Earthquake risk data is unavailable for this city.",
         "\u0627\u0633 \u0634\u06c1\u0631 \u06a9\u06d2 \u0644\u06cc\u06d2 \u0632\u0644\u0632\u0644\u06d2 \u06a9\u06d2 \u062e\u0637\u0631\u06d2 \u06a9\u0627 \u0688\u06cc\u0679\u0627 \u062f\u0633\u062a\u06cc\u0627\u0628 \u0646\u06c1\u06cc\u06ba \u06c1\u06d2\u06d4"),
        ("Next hours:", "\u0627\u06af\u0644\u06d2 \u06af\u06be\u0646\u0679\u06d2:"),
        ("Flood risk:", "\u0633\u06cc\u0644\u0627\u0628 \u06a9\u0627 \u062e\u0637\u0631\u06c1:"),
        ("Earthquake risk:", "\u0632\u0644\u0632\u0644\u06d2 \u06a9\u0627 \u062e\u0637\u0631\u06d2:"),
        ("Wildfire data:", "\u062c\u0646\u06af\u0644 \u06a9\u06cc \u0622\u06af \u06a9\u0627 \u0688\u06cc\u0679\u0627:"),
        ("Weather:", "\u0645\u0648\u0633\u0645:"),
        ("Overview:", "\u062e\u0644\u0627\u0635\u06c1:"),
        ("flood probability", "\u0633\u06cc\u0644\u0627\u0628 \u06a9\u0627 \u0627\u0645\u06a9\u0627\u0646"),
        ("damage probability", "\u0646\u0642\u0635\u0627\u0646 \u06a9\u0627 \u0627\u0645\u06a9\u0627\u0646"),
        ("risk level", "\u062e\u0637\u0631\u06d2 \u06a9\u06cc \u0633\u0637\u062d"),
        ("last observed rainfall", "\u0622\u062e\u0631\u06cc \u0645\u0634\u0627\u06c1\u062f\u06c1 \u0634\u062f\u06c1 \u0628\u0627\u0631\u0634"),
        ("river level", "\u062f\u0631\u06cc\u0627 \u06a9\u06cc \u0633\u0637\u062d"),
        ("feels like", "\u0645\u062d\u0633\u0648\u0633 \u06c1\u0648\u062a\u0627 \u06c1\u06d2"),
        ("humidity", "\u0646\u0645\u06cc"),
        ("wind", "\u06c1\u0648\u0627"),
        ("very high", "\u0628\u06c1\u062a \u0632\u06cc\u0627\u062f\u06c1"),
        ("high", "\u0632\u06cc\u0627\u062f\u06c1"),
        ("medium", "\u062f\u0631\u0645\u06cc\u0627\u0646\u06c1"),
        ("moderate", "\u062f\u0631\u0645\u06cc\u0627\u0646\u06c1"),
        ("low", "\u06a9\u0645"),
        ("Smoke", "\u062f\u06be\u0648\u0627\u06ba"),
        ("Clear", "\u0635\u0627\u0641"),
        ("Clouds", "\u0628\u0627\u062f\u0644"),
        ("Haze", "\u062f\u06be\u0646\u062f"),
        ("Mist", "\u062f\u06be\u0646\u062f"),
        ("Fog", "\u062f\u06be\u0646\u062f"),
        ("Rain", "\u0628\u0627\u0631\u0634"),
        ("Weather", "\u0645\u0648\u0633\u0645"),
        ("weather", "\u0645\u0648\u0633\u0645"),
    ],
    "hi": [
        ("City:", "\u0936\u0939\u0930:"),
        ("Wildfire data is not available in this deployment.",
         "\u0907\u0938 \u0921\u093f\u092a\u094d\u0932\u093e\u092f\u092e\u0947\u0902\u091f \u092e\u0947\u0902 \u091c\u0902\u0917\u0932 \u0915\u0940 \u0906\u0917 \u0915\u093e \u0921\u0947\u091f\u093e \u0909\u092a\u0932\u092c\u094d\u0927 \u0928\u0939\u0940\u0902 \u0939\u0948\u0964"),
        ("Weather data is unavailable for this city.",
         "\u0907\u0938 \u0936\u0939\u0930 \u0915\u0947 \u0932\u093f\u090f \u092e\u094c\u0938\u092e \u0915\u093e \u0921\u0947\u091f\u093e \u0909\u092a\u0932\u092c\u094d\u0927 \u0928\u0939\u0940\u0902 \u0939\u0948\u0964"),
        ("Flood risk data is unavailable for this city.",
         "\u0907\u0938 \u0936\u0939\u0930 \u0915\u0947 \u0932\u093f\u090f \u092c\u093e\u0922\u093c \u0915\u0947 \u0916\u0924\u0930\u0947 \u0915\u093e \u0921\u0947\u091f\u093e \u0909\u092a\u0932\u092c\u094d\u0927 \u0928\u0939\u0940\u0902 \u0939\u0948\u0964"),
        ("Earthquake risk data is unavailable for this city.",
         "\u0907\u0938 \u0936\u0939\u0930 \u0915\u0947 \u0932\u093f\u090f \u092d\u0942\u0915\u0902\u092a \u0915\u0947 \u0916\u0924\u0930\u0947 \u0915\u093e \u0921\u0947\u091f\u093e \u0909\u092a\u0932\u092c\u094d\u0927 \u0928\u0939\u0940\u0902 \u0939\u0948\u0964"),
        ("Next hours:", "\u0905\u0917\u0932\u0947 \u0918\u0902\u091f\u0947:"),
        ("Flood risk:", "\u092c\u093e\u0922\u093c \u0915\u093e \u0916\u0924\u0930\u093e:"),
        ("Earthquake risk:", "\u092d\u0942\u0915\u0902\u092a \u0915\u093e \u0916\u0924\u0930\u093e:"),
        ("Wildfire data:", "\u091c\u0902\u0917\u0932 \u0915\u0940 \u0906\u0917 \u0915\u093e \u0921\u0947\u091f\u093e:"),
        ("Weather:", "\u092e\u094c\u0938\u092e:"),
        ("Overview:", "\u0938\u093e\u0930\u093e\u0902\u0936:"),
        ("flood probability", "\u092c\u093e\u0922\u093c \u0915\u0940 \u0938\u0902\u092d\u093e\u0935\u0928\u093e"),
        ("damage probability", "\u0915\u094d\u0937\u0924\u093f \u0915\u0940 \u0938\u0902\u092d\u093e\u0935\u0928\u093e"),
        ("risk level", "\u091c\u094b\u0916\u093f\u092e \u0938\u094d\u0924\u0930"),
        ("last observed rainfall", "\u0905\u0902\u0924\u093f\u092e \u0926\u0947\u0916\u0940 \u0917\u0908 \u092c\u093e\u0930\u093f\u0936"),
        ("river level", "\u0928\u0926\u0940 \u0915\u093e \u0938\u094d\u0924\u0930"),
        ("feels like", "\u092e\u0939\u0938\u0942\u0938 \u0939\u094b\u0924\u093e \u0939\u0948"),
        ("humidity", "\u0928\u092e\u0940"),
        ("wind", "\u0939\u0935\u093e"),
        ("very high", "\u092c\u0939\u0941\u0924 \u0905\u0927\u093f\u0915"),
        ("high", "\u0905\u0927\u093f\u0915"),
        ("medium", "\u092e\u0927\u094d\u092f\u092e"),
        ("moderate", "\u092e\u0927\u094d\u092f\u092e"),
        ("low", "\u0915\u092e"),
        ("Smoke", "\u0927\u0941\u0906\u0901"),
        ("Clear", "\u0938\u093e\u092b\u093c"),
        ("Clouds", "\u092c\u093e\u0926\u0932"),
        ("Haze", "\u0927\u0941\u0902\u0927"),
        ("Mist", "\u0927\u0941\u0902\u0927"),
        ("Fog", "\u0927\u0941\u0902\u0927"),
        ("Rain", "\u092c\u093e\u0930\u093f\u0936"),
        ("Weather", "\u092e\u094c\u0938\u092e"),
        ("weather", "\u092e\u094c\u0938\u092e"),
    ],
}


def localize_data_text(text: str, language: str) -> str:
    """Translate common data labels in deterministic replies."""
    for source, target in LOCALIZED_LABELS.get(language or "en", []):
        text = text.replace(source, target)
    return text


def fallback_intro(language: str) -> str:
    """Localized lead-in for deterministic data replies."""
    return FALLBACK_INTROS.get(language or "en", FALLBACK_INTROS["en"])


def help_response(language: str) -> str:
    """Localized capability message."""
    return HELP_RESPONSES.get(language or "en", HELP_RESPONSES["en"])


def format_weather(data: Dict) -> str:
    """Format a city weather search result into a short spoken-style report."""
    if not isinstance(data, Dict) or data.get("error"):
        return "Weather data is unavailable for this city."

    current = data.get("current") or {}
    main = current.get("main") or {}
    weather_items = current.get("weather") or []
    temp = main.get("temp")
    feels_like = main.get("feels_like")
    humidity = main.get("humidity")
    wind_speed = ((current.get("wind") or {}).get("speed"))
    condition = weather_items[0].get("main") if weather_items else None
    city = data.get("city", {}).get("name") if isinstance(data.get("city"), Dict) else None

    forecast_list = ((data.get("forecast") or {}).get("list")) or []
    forecast_temps = [entry.get("main", {}).get("temp") for entry in forecast_list[:4]]
    forecast_text = ""
    if forecast_temps and all(isinstance(temp_value, (int, float)) for temp_value in forecast_temps):
        forecast_text = " Next hours: " + ", ".join("{:.0f}C".format(temp_value) for temp_value in forecast_temps) + "."

    bits = []
    if city:
        bits.append("{} weather".format(city))
    if temp is not None:
        bits.append("{:.0f}C".format(temp))
    if feels_like is not None:
        bits.append("feels like {:.0f}C".format(feels_like))
    if condition:
        bits.append(condition)
    if humidity is not None:
        bits.append("humidity {}".format(int(humidity)))
    if wind_speed is not None:
        bits.append("wind {:.0f} km/h".format(wind_speed * 3.6))
    return " ".join(bits) + "." + forecast_text


def format_flood(data: Dict) -> str:
    """Format a flood LSTM city prediction."""
    if not isinstance(data, Dict) or not data.get("success"):
        return "Flood risk data is unavailable for this city."

    prediction = data.get("prediction") or {}
    observation = data.get("observation") or {}
    probability = prediction.get("flood_probability")
    risk_level = prediction.get("risk_level")
    rainfall = observation.get("rainfall_mm")
    river_level = observation.get("river_level_m")

    bits = []
    if probability is not None:
        bits.append("flood probability {:.1f}%".format(probability * 100.0))
    if risk_level:
        bits.append("risk level {}".format(risk_level))
    if rainfall is not None:
        bits.append("last observed rainfall {:.1f} mm".format(rainfall))
    if river_level is not None:
        bits.append("river level {:.1f} m".format(river_level))
    return " ".join(bits) + "."


def format_earthquake(data: Dict) -> str:
    """Format an earthquake city risk result."""
    if not isinstance(data, Dict) or not data.get("success"):
        return "Earthquake risk data is unavailable for this city."

    prediction = data.get("prediction") or {}
    probability = prediction.get("damage_probability")
    risk_level = prediction.get("risk_level")
    bits = []
    if probability is not None:
        bits.append("damage probability {:.1f}%".format(probability * 100.0))
    if risk_level:
        bits.append("risk level {}".format(risk_level))
    return " ".join(bits) + "."


def format_context(context: Dict) -> str:
    """Turn collected context into a compact, factual block for the model."""
    parts: List[str] = []
    if context.get("weather"):
        parts.append("Weather: " + str(context["weather"]))
    if context.get("all_cities"):
        parts.append("Weather across cities: " + str(context["all_cities"]))
    if context.get("flood"):
        parts.append("Flood risk: " + str(context["flood"]))
    if context.get("earthquake"):
        parts.append("Earthquake risk: " + str(context["earthquake"]))
    if context.get("wildfire"):
        parts.append("Wildfire data: " + str(context["wildfire"]))
    if context.get("overview"):
        parts.append("Overview: " + str(context["overview"]))
    if not parts:
        return "No real-time data is available for this request."
    if context.get("city"):
        parts.insert(0, "City in focus: " + str(context["city"]))
    return "Verified data from DisasterGuard:\n" + "\n".join(parts)


def format_history(history: List[Dict]) -> str:
    """Format prior chat turns for multi-turn context."""
    if not history:
        return ""
    lines = ["Conversation so far:"]
    for message in history[-10:]:
        role = message.get("role") or message.get("type") or "user"
        content = message.get("content") or message.get("message") or ""
        lines.append("- " + str(role) + ": " + str(content))
    return "\n".join(lines)
