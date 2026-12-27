const LOCATION_CACHE_KEY = "disasterguard_user_location";
const SELECTED_LOCATION_KEY = "disasterguard_selected_location";
const CHAT_CITY_KEY = "disasterguard_chat_city";
const GEO_DENIED_KEY = "disasterguard_geo_denied";
const LOCATION_CACHE_TTL = 10 * 60 * 1000;
const IP_FETCH_TIMEOUT = 4000;
const GENERIC_CITY_NAMES = ["pakistan", "unknown", "current location", "none", "null"];

function usableCityName(name) {
    if (!name || typeof name !== "string") return null;
    const value = name.trim();
    if (!value) return null;
    return GENERIC_CITY_NAMES.indexOf(value.toLowerCase()) === -1 ? value : null;
}

function readCachedLocation() {
    try {
        const raw = localStorage.getItem(LOCATION_CACHE_KEY);
        if (!raw) return null;
        const parsed = JSON.parse(raw);
        if (!parsed || !parsed.timestamp || Date.now() - parsed.timestamp > LOCATION_CACHE_TTL) {
            localStorage.removeItem(LOCATION_CACHE_KEY);
            return null;
        }
        return parsed.value;
    } catch (error) {
        return null;
    }
}

function writeCachedLocation(value) {
    try {
        localStorage.setItem(LOCATION_CACHE_KEY, JSON.stringify({ value, timestamp: Date.now() }));
    } catch (error) {
        // Ignore storage errors.
    }
}

function getSelectedLocation() {
    for (const store of [sessionStorage, localStorage]) {
        try {
            const raw = store.getItem(SELECTED_LOCATION_KEY);
            if (raw) return JSON.parse(raw);
        } catch (error) {
            // try the next store
        }
    }
    return null;
}

function setSelectedLocation(value) {
    for (const store of [sessionStorage, localStorage]) {
        try {
            store.setItem(SELECTED_LOCATION_KEY, JSON.stringify(value));
        } catch (error) {
            // Ignore storage errors.
        }
    }
}

function clearSelectedLocation() {
    for (const store of [sessionStorage, localStorage]) {
        try {
            store.removeItem(SELECTED_LOCATION_KEY);
        } catch (error) {
            // Ignore storage errors.
        }
    }
}

function getChatCity() {
    try {
        const raw = localStorage.getItem(CHAT_CITY_KEY);
        if (!raw) return null;
        const parsed = JSON.parse(raw);
        return parsed && parsed.city ? parsed.city : raw;
    } catch (error) {
        return null;
    }
}

function setChatCity(city) {
    if (!city) return;
    try {
        localStorage.setItem(CHAT_CITY_KEY, JSON.stringify({ city, timestamp: Date.now() }));
    } catch (error) {
        // Ignore storage errors.
    }
}

function geoDeniedThisSession() {
    try {
        return sessionStorage.getItem(GEO_DENIED_KEY) === "1";
    } catch (error) {
        return false;
    }
}

function markGeoDenied() {
    try {
        sessionStorage.setItem(GEO_DENIED_KEY, "1");
    } catch (error) {
        // Ignore storage errors.
    }
}

async function fetchJsonWithTimeout(url, options, timeoutMs) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeoutMs || IP_FETCH_TIMEOUT);
    try {
        const response = await fetch(url, Object.assign({ cache: "no-store", signal: controller.signal }, options || {}));
        if (!response.ok) return null;
        return await response.json();
    } catch (error) {
        return null;
    } finally {
        clearTimeout(timer);
    }
}

function gpsPosition() {
    return new Promise((resolve, reject) => {
        if (!navigator.geolocation) {
            markGeoDenied();
            reject(new Error("Geolocation is not supported"));
            return;
        }
        navigator.geolocation.getCurrentPosition(resolve, reject, {
            enableHighAccuracy: true,
            timeout: 8000,
            maximumAge: 300000
        });
    });
}

async function reverseCityFromWeather(lat, lon) {
    try {
        const response = await fetch(`/api/weather/current?lat=${encodeURIComponent(lat)}&lon=${encodeURIComponent(lon)}`);
        if (!response.ok) return null;
        const data = await response.json();
        return data && data.name ? data.name : null;
    } catch (error) {
        return null;
    }
}

const BROWSER_IP_PROVIDERS = [
    {
        name: "ipwho.is",
        url: "https://ipwho.is/",
        parse(data) {
            if (!data || data.success === false) return null;
            return {
                latitude: data.latitude,
                longitude: data.longitude,
                city: data.city,
                country: data.country
            };
        }
    },
    {
        name: "get.geojs.io",
        url: "https://get.geojs.io/v1/ip/geo.json",
        parse(data) {
            if (!data) return null;
            return {
                latitude: data.latitude,
                longitude: data.longitude,
                city: data.city || data.region,
                country: data.country
            };
        }
    },
    {
        name: "freeipapi.com",
        url: "https://freeipapi.com/api/json",
        parse(data) {
            if (!data) return null;
            return {
                latitude: data.latitude,
                longitude: data.longitude,
                city: data.cityName,
                country: data.countryName
            };
        }
    }
];

async function browserIpLocation() {
    for (const provider of BROWSER_IP_PROVIDERS) {
        const data = await fetchJsonWithTimeout(provider.url, {}, IP_FETCH_TIMEOUT);
        if (!data) continue;
        let parsed = null;
        try {
            parsed = provider.parse(data);
        } catch (error) {
            parsed = null;
        }
        if (!parsed) continue;
        const latitude = Number(parsed.latitude);
        const longitude = Number(parsed.longitude);
        if (!isFinite(latitude) || !isFinite(longitude) || (latitude === 0 && longitude === 0)) {
            continue;
        }
        return {
            latitude,
            longitude,
            city: parsed.city || "Current location",
            country: parsed.country || "Unknown",
            source: "ip",
            provider: provider.name
        };
    }
    return null;
}

async function ipLocation() {
    let data = await fetchJsonWithTimeout("/api/weather/ip-location", {}, 7000);
    if (!data) {
        data = await fetchJsonWithTimeout("/api/weather/my-location", {}, 10000);
    }
    if (!data) throw new Error("IP location unavailable");
    const location = data.location || {};
    const latitude = Number(location.lat || location.latitude || 0);
    const longitude = Number(location.lon || location.longitude || 0);
    if (!isFinite(latitude) || !isFinite(longitude) || (latitude === 0 && longitude === 0)) {
        throw new Error("IP location has no coordinates");
    }
    return {
        latitude,
        longitude,
        city: location.city || "Unknown",
        country: location.country || location.country_name || "Unknown",
        source: location.source === "fallback" ? "fallback" : "ip"
    };
}

async function guessFromIp() {
    // Prefer the browser's own public IP location so it reflects the real user,
    // not the server hosting the backend.
    const browserValue = await browserIpLocation();
    if (browserValue) {
        writeCachedLocation(browserValue);
        return browserValue;
    }
    try {
        const value = await ipLocation();
        if (value.latitude || value.longitude) {
            writeCachedLocation(value);
            return value;
        }
    } catch (fallbackError) {
        // keep going
    }
    return null;
}

async function detectOwnLocation(force = false) {
    if (!force) {
        const cached = readCachedLocation();
        if (cached) return cached;
    }

    if (force || !geoDeniedThisSession()) {
        try {
            const position = await gpsPosition();
            const latitude = position.coords.latitude;
            const longitude = position.coords.longitude;
            const city = await reverseCityFromWeather(latitude, longitude);
            const value = {
                latitude,
                longitude,
                city: city || "Current location",
                country: "Unknown",
                source: "gps"
            };
            writeCachedLocation(value);
            return value;
        } catch (error) {
            if (!navigator.geolocation || (error && (error.code === 1 || /denied|permission/i.test(error.message || "")))) {
                markGeoDenied();
            }
        }
    }

    const guessed = await guessFromIp();
    if (guessed) return guessed;

    // Last resort; not cached so the next page load retries GPS/IP detection.
    return {
        latitude: 33.6844,
        longitude: 73.0479,
        city: "Islamabad",
        country: "Pakistan",
        source: "default"
    };
}

async function resolveCity() {
    const chatCity = usableCityName(getChatCity());
    if (chatCity) return chatCity;
    const selected = getSelectedLocation();
    const selectedCity = selected && usableCityName(selected.city);
    if (selectedCity) return selectedCity;
    const cached = readCachedLocation();
    const cachedCity = cached && usableCityName(cached.city);
    if (cachedCity) return cachedCity;
    const guessed = await guessFromIp();
    return guessed ? usableCityName(guessed.city) : null;
}

async function searchLocation(city) {
    const response = await fetch(`/api/weather/search?city=${encodeURIComponent(city)}`);
    if (!response.ok) throw new Error(`Location search returned ${response.status}`);
    const data = await response.json();
    const place = data.city || {};
    const value = {
        latitude: Number(place.lat || 0),
        longitude: Number(place.lng || place.lon || 0),
        city: place.name || city,
        country: place.province || "Pakistan",
        source: "search"
    };
    setSelectedLocation(value);
    setChatCity(value.city);
    return value;
}

async function getActiveLocation(forceOwn = false) {
    if (!forceOwn) {
        const selected = getSelectedLocation();
        if (selected) return selected;
    }
    return detectOwnLocation(forceOwn);
}

window.DisasterLocation = {
    detectOwn: detectOwnLocation,
    detect: getActiveLocation,
    search: searchLocation,
    clearSelected: clearSelectedLocation,
    getSelected: getSelectedLocation,
    getChatCity: getChatCity,
    setChatCity: setChatCity,
    guessFromIp: guessFromIp,
    resolveCity: resolveCity,
    usableCity: usableCityName
};

async function initGlobalLocation() {
    try {
        await DisasterLocation.detectOwn();
    } catch (error) {
        // Location detection is best-effort; pages still load.
    }
}

if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initGlobalLocation);
} else {
    initGlobalLocation();
}
