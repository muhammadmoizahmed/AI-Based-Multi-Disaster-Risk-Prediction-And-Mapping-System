<p align="center">
  <img src="logo.png" alt="DisasterGuard — Predict. Prepare. Protect." width="300">
</p>

<p align="center">
  <strong>AI-Powered Multi-Disaster Risk Prediction &amp; Mapping System for Pakistan</strong>
</p>

<p align="center">
  <img src="assets/badges/python.svg" alt="Python 3.8+">
  <img src="assets/badges/fastapi.svg" alt="FastAPI 0.109.0">
  <img src="assets/badges/tensorflow.svg" alt="TensorFlow 2.15.0">
  <img src="assets/badges/scikit-learn.svg" alt="scikit-learn 1.4.0">
  <img src="assets/badges/pwa.svg" alt="PWA Installable">
  <img src="assets/badges/final-year-project.svg" alt="Final Year Project">
</p>

<p align="center">
  <a href="#overview">Overview</a> &bull;
  <a href="#disaster-modules">Modules</a> &bull;
  <a href="#tech-stack">Tech Stack</a> &bull;
  <a href="#api-reference">API Reference</a> &bull;
  <a href="#quick-start">Quick Start</a> &bull;
  <a href="#deployment">Deployment</a>
</p>

---

## Overview

**DisasterGuard** is an end-to-end disaster monitoring, prediction and early-warning platform built for Pakistan. It combines **three trained machine-learning models**, **live external data feeds**, an **AI chat assistant**, a complete **authentication system**, and an **admin console** behind a single FastAPI server.

The platform tracks three priority hazards — **earthquakes, floods and wildfires** — and turns live signals (weather, seismic events, satellite imagery) into risk scores, mapped alerts and actionable guidance for communities and emergency responders.

### Highlights

- **Three integrated ML models** — RandomForest (earthquake), LSTM (flood) and CNN (wildfire satellite imagery), each with persisted artifacts, metrics and dedicated REST endpoints.
- **Live data pipelines** — OpenWeatherMap, USGS, NASA EONET/POWER, GDACS, NOAA and satellite tile providers.
- **AI disaster assistant** — Gemini-powered chat with automatic model fallback on quota exhaustion, persistent per-user history (database sync + guest sessions) and name personalization.
- **Location-aware by default** — browser GPS with automatic multi-provider IP fallback (`ipwho.is` → `get.geojs.io` → `freeipapi.com` → backend `ipapi.co`); weather, forecast, flood, dashboard, alerts, earthquake and wildfire pages use the selected/GPS/IP-guessed city when geolocation is denied, with Islamabad as the final fallback.
- **Full authentication** — email verification PINs, password reset, 2FA, JWT sessions, Google & GitHub OAuth2.
- **Role-based admin console** — user management, ML model registry, API health, logs and alert configuration.
- **Progressive Web App** — installable on Android/iOS browsers with offline fallback, app icons and splash screens.
- **Responsive dark UI** — mobile-first layout across 12 user pages and 11 admin pages.

---

## Disaster Modules

| Module | Model | Task | Status |
|--------|-------|------|--------|
| **Earthquake Risk** | RandomForestClassifier (`v3.0.0`) | Damage-risk classification from 26 seismic/context features | ✅ Trained & integrated |
| **Flood Risk** | Keras LSTM (`v1.0.0`) | Next-record flood risk from a 14-step lookback window | ✅ Trained & integrated |
| **Wildfire Burn-Scar Detection** | Keras CNN `wildfire_cnn_v1` (`v1.0.0`) | Pre-fire vs. post-fire satellite patch classification (96×96 RGB) | ✅ Trained & integrated |
| **Current Weather & Forecast** | OpenWeatherMap API | Live conditions, 5-day forecast, Pakistan cities | ✅ Integrated |
| **AI Disaster Chat** | Google Gemini (fallback chain) | Disaster Q&A for Pakistan context | ✅ Integrated |

### Earthquake — RandomForest

- **Dataset:** 643 events (2020–2025), 30 damaging events (4.67% positive rate)
- **Features:** `context` set — 26 features (location, magnitude, depth, fault distance, temporal, prior-event history)
- **Deployment threshold:** `0.19` (F2 / safety-optimised); risk boundaries: low < 0.25, moderate < 0.5, high < 0.75
- **Repeated stratified CV (5 folds × 3 repeats):** PR-AUC **0.982 ± 0.024**, precision **0.907**, recall **0.877**, F1 **0.876**, accuracy **0.988**
- **Temporal CV:** PR-AUC **0.939**, precision **0.867**, recall **0.783**, F1 **0.819**
- **Holdout (final 20 %, 129 events / 6 damaging):** tracked as raw counts only — threshold 0.50: TP 4, FN 2, TN 123; threshold 0.19: TP 6, FN 0, TN 123. With only six positives, holdout percentages are unstable and not used as headline metrics.
- **Artifacts:** `backend/ml/artifacts/earthquake_model.joblib`, metrics, plots, feature importance
- **Docs:** [Model](docs/EARTHQUAKE_MODEL_DOCUMENTATION.md) · [Module](docs/EARTHQUAKE_MODULE_DOCUMENTATION.md) · [Deployment Guide](docs/EARTHQUAKE_DEPLOYMENT_GUIDE.md) · [Operations](docs/EARTHQUAKE_OPERATIONS_GUIDE.md)

### Flood — Keras LSTM

- **Dataset:** `datasets/pakistan_flood_dataset_2020_2025 (1).csv`
- **Architecture:** Keras LSTM, lookback **14** records, forecast horizon = next observed record per city
- **Features:** `rainfall_mm`, `river_level_m`, `latitude`, `longitude`, `days_since_previous`, `month_sin`, `month_cos`
- **Splits:** 606 train / 130 validation / 131 test sequences (chronological)
- **Test metrics:** accuracy **82.4 %**, precision **0.732**, recall **0.837**, F1 **0.781**, ROC-AUC **0.865**, PR-AUC **0.765**
- **Artifacts:** `backend/ml/artifacts/flood_lstm/flood_lstm.keras`, `scaler.joblib`, metadata
- **Docs:** [Model](docs/FLOOD_LSTM_DOCUMENTATION.md) · [Integration](docs/FLOOD_LSTM_INTEGRATION_REPORT.md) · [Verification](docs/FLOOD_LSTM_VERIFICATION_REPORT.md)

### Wildfire — Satellite-Image CNN

- **Dataset:** 100,240 RGB 256×256 satellite patches (`before/` = pre-fire, `after/` = burn-scar), resized to 96×96
- **Splits (chronological date blocks, no same-day leakage):** 80,421 train / 10,315 validation / 9,504 test
- **Architecture:** 4-block Conv+BN+ReLU+MaxPool CNN, GlobalAveragePooling → Dense(64) → sigmoid; augmentation on training only
- **Test metrics:** accuracy **94.5 %**, precision **0.991**, recall **0.898**, F1 **0.942**, ROC-AUC **0.997**, PR-AUC **0.996**
- **Artifacts:** `backend/ml/artifacts/wildfire_cnn/cnn_96/best_model.keras`, metrics, training history
- **Docs:** [Wildfire CNN](docs/WILDFIRE_CNN.md)

---

## Architecture

```
┌──────────────────────────────────────────────────────────────────────┐
│                        Frontend (HTML / CSS / JS / PWA)              │
│  Public pages · User dashboard · Disaster pages · Admin console     │
└───────────────────────────────┬──────────────────────────────────────┘
                                │  HTTPS / JSON  (/api/*)
┌───────────────────────────────▼──────────────────────────────────────┐
│                      FastAPI Backend  (backend/main.py)              │
│                                                                      │
│  Routes:  auth · weather · ai · earthquake · flood-lstm · wildfire   │
│           user · admin · contact · static frontend serving           │
│                                                                      │
│  Services: weather · gemini · chat_nlp · oauth · email ·             │
│            earthquake · flood_lstm · wildfire · usgs · satellite     │
│                                                                      │
│  Startup: database init · model preloading · risk-alert loop (5 min) │
└───────┬──────────────────┬──────────────────┬────────────────────────┘
        │                  │                  │
   PostgreSQL /        ML Artifacts      External APIs
   SQLite (dev)      (joblib / keras)   OpenWeatherMap · USGS ·
                                         NASA EONET/POWER · GDACS ·
                                         NOAA · Gemini · OAuth2
```

---

## Tech Stack

| Layer | Technologies |
|-------|--------------|
| **Frontend** | HTML5, CSS3 (custom dark theme + responsive), vanilla JavaScript (ES6+), PWA (`manifest.webmanifest`, Service Worker, offline page), Chart.js / Leaflet-style map tooling (`risk-map.js`) |
| **Backend** | Python 3.8+, FastAPI 0.109.0, Uvicorn 0.27.0, Pydantic 2.5.0, python-jose 3.5.0 |
| **Machine Learning** | scikit-learn 1.4.0, XGBoost 2.0.3, TensorFlow 2.15.0, pandas 2.2.0, NumPy 1.26.3, joblib 1.3.2, Pillow |
| **Database** | PostgreSQL (default, via `psycopg2-binary`), SQLite (local development only) |
| **Email** | SMTP (Gmail-compatible) — verification PINs, password reset, 2FA, risk alerts |
| **Testing** | pytest 8.3.5, httpx 0.27.2 |
| **External Services** | OpenWeatherMap, USGS Earthquake API, NASA EONET, NASA POWER, GDACS, NOAA NGDC, Google Gemini, Google OAuth2, GitHub OAuth2, ipwho.is, get.geojs.io, freeipapi.com, ipapi.co |

---

## Project Structure

```
AI-Based-Multi-Disaster-Risk-Prediction-And-Mapping-System/
│
├── backend/
│   ├── main.py                     # FastAPI entry point, model preload, alert loop
│   ├── requirements.txt            # Python dependencies (pinned versions)
│   ├── init_db.py                  # Database initialization + admin seed
│   ├── db_setup.sql                # SQL schema for PostgreSQL
│   ├── add_test_users.py           # Seed test accounts
│   ├── database/
│   │   ├── db_config.py            # PostgreSQL / SQLite configuration
│   │   ├── db_auth.py              # Sessions, PINs, 2FA
│   │   ├── db_users.py             # User CRUD
│   │   ├── db_chat.py              # Per-user / per-session chat history
│   │   └── db_app_data.py          # Alerts, predictions, risk refresh
│   ├── models/                     # Pydantic request/response schemas
│   ├── routes/
│   │   ├── auth.py                 # /api/auth/*        (login, register, PIN, OAuth, 2FA)
│   │   ├── weather.py              # /api/weather/*
│   │   ├── ai.py                   # /api/ai/chat, /api/ai/chat/history
│   │   ├── earthquake.py           # /api/earthquake/*
│   │   ├── flood_lstm.py           # /api/flood-lstm/*
│   │   ├── wildfire.py             # /api/wildfire/*
│   │   ├── user.py                 # /api/user/*, /api/alerts/*
│   │   ├── admin.py                # /api/admin/*
│   │   └── contact.py              # /api/contact
│   ├── services/
│   │   ├── weather_service.py      # OpenWeatherMap (5-min cache) + IP location fallback
│   │   ├── gemini_service.py       # AI chat with model fallback chain
│   │   ├── chat_nlp.py             # Intent routing for chat
│   │   ├── oauth_service.py        # Google / GitHub OAuth2
│   │   ├── email_service.py        # SMTP emails
│   │   ├── earthquake_service.py   # RandomForest inference
│   │   ├── flood_lstm_service.py   # LSTM inference
│   │   ├── wildfire_service.py     # CNN inference
│   │   ├── wildfire_satellite.py   # Satellite tile fetching
│   │   └── usgs_earthquake_service.py
│   ├── utils/                      # security.py, dependencies.py, helpers.py
│   ├── ml/
│   │   ├── train_earthquake.py     # Earthquake training pipeline
│   │   ├── train_flood_lstm.py     # Flood LSTM training pipeline
│   │   ├── train_wildfire_cnn_images.py  # Wildfire CNN training
│   │   ├── earthquake_features.py  # Feature engineering
│   │   ├── wildfire_images.py      # Dataset scanning + resumable image cache
│   │   ├── notebooks/              # Training notebooks
│   │   └── artifacts/              # Trained models, metrics, plots
│   └── tests/                      # pytest suite (earthquake, flood, wildfire, contact, email)
│
├── frontend/
│   ├── index.html                  # Landing page
│   ├── login.html / register.html / verify-email.html / forgot-password.html
│   ├── oauth-callback.html
│   ├── dashboard.html              # User dashboard
│   ├── terms.html / privacy.html / offline.html
│   ├── manifest.webmanifest        # PWA manifest
│   ├── sw.js                       # Service worker
│   ├── pages/                      # alerts, api-dashboard, earthquake, flood, forecast,
│   │                               # heatmap, history, live-chat, profile, settings, weather, wildfire
│   ├── admin/                      # admin-login, dashboard, users, edit-user, models,
│   │                               # api-monitor, api-dashboard, config, logs, admin-settings
│   ├── css/                        # styles.css, theme.css, responsive.css
│   ├── js/                         # main.js, api-config.js, pwa.js, mobile-nav.js,
│   │                               # live-data.js, risk-map.js, chat-widget.js, location.js, ui.js
│   └── assets/                     # logo.svg, logo-mark.png, app-preview.png,
│                                   # icons/ (PWA icons), splash/ (iOS splash screens)
│
├── datasets/                       # Pakistan hazard datasets 2020–2025 (CSV) + wildfire images
├── docs/                           # Module & model documentation
├── assets/badges/                  # Self-hosted README badges (inline SVG, no external requests)
├── logo.png                        # DisasterGuard brand logo (README banner)
├── api_testing.py                  # External data-source test suite
├── test_chatbot.py                 # Chat endpoint test script
├── .env.example                    # Environment variable template
└── README.md
```

---

## Frontend Pages

### Public Pages

| Page | Path | Purpose |
|------|------|---------|
| Landing | `/index.html` | Product overview, live stats, feature highlights |
| Login | `/login.html` | Email/password + Google/GitHub OAuth |
| Register | `/register.html` | Account creation with email verification PIN |
| Verify Email | `/verify-email.html` | PIN verification |
| Forgot Password | `/forgot-password.html` | Password reset via PIN |
| OAuth Callback | `/oauth-callback.html` | Handles OAuth2 redirect + token exchange |
| Terms | `/terms.html` | Terms of service |
| Privacy | `/privacy.html` | Privacy policy |
| Offline | `/offline.html` | PWA offline fallback page |

### User Pages (Authentication Required)

| Page | Path | Purpose |
|------|------|---------|
| Dashboard | `/dashboard.html` | Personal risk overview, alerts and stats |
| Weather | `/pages/weather.html` | Current conditions + 5-day forecast (selected/GPS/IP-guessed city) |
| Forecast | `/pages/forecast.html` | Extended forecast view (selected/GPS/IP-guessed city) |
| Flood | `/pages/flood.html` | LSTM flood risk, city prediction & what-if (selected/GPS/IP-guessed city) |
| Earthquake | `/pages/earthquake.html` | City risk, USGS events, model info |
| Wildfire | `/pages/wildfire.html` | Satellite patch + CNN burn-scar check |
| Alerts | `/pages/alerts.html` | Emergency alerts inbox |
| Heatmap | `/pages/heatmap.html` | Risk heatmap |
| History | `/pages/history.html` | Activity history |
| Live Chat | `/pages/live-chat.html` | AI disaster assistant with persistent per-user chat history |
| API Dashboard | `/pages/api-dashboard.html` | Data-source status |
| Profile | `/pages/profile.html` | Profile management |
| Settings | `/pages/settings.html` | Account & preferences |

### Admin Pages (Admin Role Required)

| Page | Path | Purpose |
|------|------|---------|
| Admin Login | `/admin/admin-login.html` | Admin authentication |
| Admin Dashboard | `/admin/dashboard.html` | System metrics & overview |
| Users | `/admin/users.html` | List / search / update / delete users |
| Edit User | `/admin/edit-user.html` | Edit a single user |
| Models | `/admin/models.html` | ML model registry & health |
| API Monitor | `/admin/api-monitor.html` | API health checks |
| API Dashboard | `/admin/api-dashboard.html` | Live data-source dashboard |
| Alert Config | `/admin/config.html` | Alert configuration |
| Logs | `/admin/logs.html` | System logs |
| Admin Settings | `/admin/admin-settings.html` | Admin preferences |

---

## API Reference

**Base URL (local):** `http://localhost:5000` — Interactive docs at `/docs` (Swagger UI) and `/redoc`.

### Authentication — `/api/auth`

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET` | `/session` | Validate current JWT session |
| `POST` | `/login` | Email/password login (returns JWT) |
| `POST` | `/verify-2fa` | Complete 2FA challenge |
| `POST` | `/register` | Register and send verification PIN |
| `POST` | `/verify-pin` | Verify email PIN |
| `POST` | `/resend-pin` | Resend verification PIN |
| `POST` | `/forgot-password` | Send password reset PIN |
| `POST` | `/reset-password` | Reset password with PIN |
| `POST` | `/update-location` | Update user location |
| `GET` | `/google` · `/google/callback` | Google OAuth2 flow |
| `GET` | `/github` · `/github/callback` | GitHub OAuth2 flow |

### Earthquake — `/api/earthquake`

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET` | `/model-info` | Model metadata, metrics, threshold |
| `POST` | `/predict` | Predict damage risk from event features |
| `GET` | `/risk-by-city?city=` | Risk score for a Pakistani city |
| `GET` | `/events?city=&limit=` | Historical events for a city |
| `GET` | `/cities` | Supported cities |
| `GET` | `/overview` | Earthquake overview for UI |
| `GET` | `/risk-overview` | Risk summary across cities |
| `GET` | `/usgs-events` | Live USGS seismic events |

### Flood (LSTM) — `/api/flood-lstm`

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET` | `/model-info` | Model metadata, lookback, metrics |
| `GET` | `/cities` | Cities covered by the model |
| `GET` | `/history?city=` | Historical records |
| `GET` | `/overview` | Flood overview for UI |
| `POST` | `/predict` | Predict next-record flood risk |
| `GET` | `/predict-by-city?city=` | City-level prediction |
| `POST` | `/what-if` | Scenario simulation with custom inputs |

### Wildfire — `/api/wildfire`

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET` | `/model-info` | Model metadata, input shape, metrics |
| `GET` | `/satellite?lat=&lon=` | Fetch live satellite patch |
| `GET` | `/geocode?q=` | Place search → coordinates |
| `GET` | `/events` | Active fire reports (NASA EONET) |
| `POST` | `/predict` | Classify patch / upload → burn-scar probability |
| `GET` | `/predictions` | Stored prediction history |

### Weather — `/api/weather`

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET` | `/config` | Public config (API key presence) |
| `GET` | `/current?lat=&lon=` | Current weather |
| `GET` | `/forecast?lat=&lon=` | 5-day forecast |
| `GET` | `/my-location` | Weather for caller IP location (`X-Forwarded-For` aware) |
| `GET` | `/ip-location` | Client IP location guess (ipwho.is → get.geojs.io → ipapi.co, Islamabad fallback) |
| `GET` | `/pakistan-cities` | Major Pakistani cities |
| `GET` | `/search?city=` | City search |
| `GET` | `/autocomplete?query=` | City name suggestions |

### AI Chat — `/api/ai`

| Method | Endpoint | Description |
|--------|----------|-------------|
| `POST` | `/chat` | `{ "message": "...", "city": "...", "session_id": "...", "history": [...] }` → `{ "response": "...", "city": "..." }`; optional auth (Bearer/cookie) persists history per user, guests per `session_id` |
| `GET` | `/chat/history?session_id=&limit=` | Load stored chat history (authenticated user or guest session) |
| `DELETE` | `/chat/history?session_id=` | Clear stored chat history |

### User — `/api/user` & `/api/alerts`

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET` / `PUT` | `/api/user/profile` | Get / update profile |
| `GET` | `/api/user/settings` | User settings |
| `POST` | `/api/user/password` | Change password |
| `POST` | `/api/user/2fa` | Toggle 2FA |
| `POST` | `/api/user/test-email` | Send test email |
| `GET` | `/api/user/history` | User activity history |
| `GET` | `/api/user/activity` | Recent activity |
| `GET` | `/api/alerts` | List alert notifications |
| `POST` | `/api/alerts/read-all` | Mark all alerts read |
| `POST` | `/api/alerts/{alert_id}/read` | Mark one alert read |

### Admin — `/api/admin`

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET` | `/users?page=&search=` | Paginated user list |
| `GET` / `PUT` / `DELETE` | `/users/{user_id}` | Get / update / delete user |
| `GET` | `/metrics` | System metrics |
| `GET` | `/dashboard` | Admin dashboard aggregate |
| `GET` | `/models` | Registered ML models |
| `GET` | `/health` | Backend health summary |
| `GET` | `/logs` | System logs |
| `GET` / `PUT` | `/config` | Read / update alert config |
| `POST` | `/change-password` | Admin password change |

### General

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET` | `/health` | Liveness probe |
| `GET` | `/ready` | Readiness probe (DB + all 3 models) |
| `GET` | `/` | Redirect to `/index.html` |
| `GET` | `/admin` | Redirect to `/admin/admin-login.html` |
| `GET` | `/api/landing/info` | Landing page content |
| `GET` | `/api/db/test` | Database connectivity check |
| `POST` | `/api/contact` | Contact form |
| `GET` | `/{path}` | Serve static frontend files |

---

## Data Sources

| Source | Used For |
|--------|----------|
| **OpenWeatherMap** | Live weather, 5-day forecasts, flood-model live inputs |
| **USGS Earthquake API** | Live seismic events (`/api/earthquake/usgs-events`) |
| **NASA EONET** | Active natural events / wildfire reports |
| **NASA POWER** | Rainfall and climate data |
| **GDACS** | Global disaster alerts |
| **NOAA NGDC** | Historical tsunami data |
| **Google Gemini** | AI chat assistant (model fallback chain) |
| **Google / GitHub OAuth2** | Social login |
| **ipwho.is, get.geojs.io, freeipapi.com, ipapi.co** | Multi-provider IP geolocation fallback (browser + backend) |
| **Local datasets** | Pakistan hazards 2020–2025 (CSV) + wildfire satellite images |

---

## Database

- **Default (production):** PostgreSQL — `USE_SQLITE=false`, configured via `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`.
- **Local development:** SQLite — set `USE_SQLITE=true`; DB file at `backend/disasterguard.db`.
- **Auto-migration:** tables are created on startup via `initialize_database()`.

### Core Tables

| Table | Purpose |
|-------|---------|
| `users` | Accounts: name, email, hashed password, role (`user`/`admin`), phone, location, OAuth provider, status, timestamps |
| `alerts` | Risk and emergency alerts per user with read state |
| `predictions` | Stored disaster predictions |
| `flood_lstm_predictions` | Stored flood LSTM outputs |
| `chat_messages` | Persistent chat history: `user_id` (nullable), `session_id`, `role` (`user`/`bot`), `content`, `city`, timestamp |

---

## Quick Start

### Prerequisites

- Python **3.8+**
- PostgreSQL server (production) **or** SQLite for local development
- API keys: OpenWeatherMap, Gemini (optional: OAuth, SMTP)

### 1. Clone & Install

```bash
git clone https://github.com/muhammadmoizahmed/AI-Based-Multi-Disaster-Risk-Prediction-And-Mapping-System.git
cd AI-Based-Multi-Disaster-Risk-Prediction-And-Mapping-System
pip install -r backend/requirements.txt
```

### 2. Configure Environment

Copy `.env.example` to `.env` in the project root and fill in values:

```env
# Database — PostgreSQL by default; set USE_SQLITE=true for local SQLite
USE_SQLITE=false
DB_HOST=localhost
DB_PORT=5432
DB_NAME=disasterguard
DB_USER=postgres
DB_PASSWORD=change-me

# Server
HOST=0.0.0.0
PORT=5000
FRONTEND_BASE_URL=http://localhost:5000
ALLOWED_ORIGINS=http://localhost:5000
SECRET_KEY=your-strong-secret-key

# Admin bootstrap (required to seed the admin account)
ADMIN_EMAIL=admin@disasterguard.com
ADMIN_PASSWORD=your-strong-admin-password

# Weather (open_weather_api preferred; legacy key as fallback)
open_weather_api=YOUR_OPENWEATHER_API_KEY

# AI chat (comma-separated fallback chain)
gemini_key=YOUR_GEMINI_API_KEY
gemini_model=gemini-3.1-flash-lite,gemini-flash-lite-latest,gemini-2.5-flash-lite

# Email (verification PINs, reset, 2FA, risk alerts)
SMTP_EMAIL=your-email@gmail.com
SMTP_PASSWORD=your-app-password
SMTP_HOST=smtp.gmail.com
SMTP_PORT=587
ALERT_EMAILS_ENABLED=true

# OAuth (optional)
google_client_id=
google_client_secret=
github_client_id=
github_client_secret=
```

### 3. Initialize Database

```bash
cd backend
python init_db.py
```

### 4. Run

```bash
cd backend
python main.py
```

Or with auto-reload:

```bash
uvicorn backend.main:app --host 0.0.0.0 --port 5000 --reload
```

Open **http://localhost:5000** — landing page, login at `/login.html`, admin at `/admin/admin-login.html`, Swagger at `/docs`.

---

## Testing

```bash
# Backend unit/integration tests
pytest backend/tests

# External data-source checks
python api_testing.py

# Chat assistant check
python test_chatbot.py
```

---

## Model Training

Trained artifacts are already included in `backend/ml/artifacts/`. To retrain:

```bash
# Earthquake — RandomForest
python backend/ml/train_earthquake.py

# Flood — Keras LSTM
python backend/ml/train_flood_lstm.py

# Wildfire — CNN (requires TensorFlow 2.15 + image dataset)
pip install -r backend/ml/requirements_wildfire.txt
python backend/ml/train_wildfire_cnn_images.py
```

---

## Deployment

### Frontend — Cloudflare Pages (recommended)

The frontend is fully static (`frontend/`), so it can be served from Cloudflare's global edge network:

1. Create a **Cloudflare Pages** project connected to this repository.
2. Build command: *(none)* — output directory: `frontend`.
3. Point API calls to your deployed backend by setting one of:
   - `window.DISASTERGUARD_API_ORIGIN = "https://your-backend.example.com"` before `api-config.js`, **or**
   - `localStorage.setItem("api_origin", "https://your-backend.example.com")`.
4. Add the Pages domain to the backend's `ALLOWED_ORIGINS`.

### Backend — Python hosting

FastAPI runs on any Python host with WebSocket/HTTP support (Render, Railway, Fly.io, VPS + Docker). Requirements:

- Set all `.env` values (use PostgreSQL, not SQLite).
- Mount or ship `backend/ml/artifacts/` (model files are required at startup).
- Run with `uvicorn backend.main:app --host 0.0.0.0 --port $PORT` (or `python backend/main.py`).
- Health checks: `/health` (liveness) and `/ready` (DB + earthquake, flood, wildfire models).

### Mobile (PWA)

DisasterGuard is installable directly from the browser — no native build required:

- `manifest.webmanifest` defines app name, theme, display mode and icons (192/512 + maskable).
- `sw.js` caches the app shell and serves `offline.html` when the network is unavailable.
- `pages/splash/` provides iOS launch screens; `apple-touch-icon` is included.
- On Android (Chrome): **Menu → Install app**; on iOS (Safari): **Share → Add to Home Screen**.

---

## Documentation

| Document | Description |
|----------|-------------|
| [Earthquake Model](docs/EARTHQUAKE_MODEL_DOCUMENTATION.md) | Dataset, features, training, metrics, thresholds |
| [Earthquake Module](docs/EARTHQUAKE_MODULE_DOCUMENTATION.md) | API and frontend integration |
| [Earthquake Deployment Guide](docs/EARTHQUAKE_DEPLOYMENT_GUIDE.md) | Production deployment steps |
| [Earthquake Operations Guide](docs/EARTHQUAKE_OPERATIONS_GUIDE.md) | Running & maintaining the module |
| [Earthquake Production Audit](docs/EARTHQUAKE_PRODUCTION_AUDIT.md) | Production readiness audit |
| [Flood LSTM](docs/FLOOD_LSTM_DOCUMENTATION.md) | Flood model design and metrics |
| [Flood Integration](docs/FLOOD_LSTM_INTEGRATION_REPORT.md) | Backend/frontend integration |
| [Flood Verification](docs/FLOOD_LSTM_VERIFICATION_REPORT.md) | Verification results |
| [Wildfire CNN](docs/WILDFIRE_CNN.md) | Satellite CNN pipeline and API |
| [Module Flows](docs/MODULE_FLOWS.md) | End-to-end data flows per module |

---

## Roadmap

- **Hazard models:** train heatwave, landslide, cyclone and tsunami models from the prepared datasets.
- **Real-time delivery:** WebSocket live updates and push notifications.
- **Infrastructure:** Redis caching, full PostgreSQL migrations.
- **Mobile:** native wrapper (Capacitor) and deeper offline data support.
- **Integrations:** NDMA official feeds, SMS alerts (Twilio), PMD weather services.

---

## Author

<table>
  <tr>
    <td>
      <strong>Muhammad Moiz Ahmed</strong><br>
      Final Year Project — AI-Based Multi-Disaster Risk Prediction &amp; Mapping System
    </td>
  </tr>
</table>

Repository: **https://github.com/muhammadmoizahmed/AI-Based-Multi-Disaster-Risk-Prediction-And-Mapping-System**

---

## Notes

- Set a strong `SECRET_KEY` and `ADMIN_PASSWORD` in production; never commit `.env`.
- Restrict `ALLOWED_ORIGINS` to your deployed domains.
- Verification PINs and sessions are persisted in the database, so they survive restarts.
- Model artifacts under `backend/ml/artifacts/` are required at runtime; keep them aligned with the pinned library versions in `requirements.txt`.
