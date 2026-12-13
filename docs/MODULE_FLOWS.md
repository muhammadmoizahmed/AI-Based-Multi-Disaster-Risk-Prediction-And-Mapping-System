# Module Flows

## Earthquake
Frontend (earthquake.html) → /api/earthquake/predict → earthquake_service.py → RandomForest model (artifacts) → risk score → frontend.
Training: datasets/pakistan_earthquake_2020_2025.csv → train_earthquake.py → artifacts (model, metrics, plots).

## Flood (LSTM)
Frontend (flood.html) → /api/flood/predict → flood_lstm_service.py → flood_lstm.keras + scaler → risk → frontend.
Training: datasets/pakistan_flood_dataset_2020_2025.csv → train_flood_lstm.py → artifacts/flood_lstm/.

## Wildfire (planned)
Frontend (wildfire.html) → /api/wildfire/predict → wildfire_service → wildfire model → risk → frontend.
Training: datasets/pakistan_wildfire_2020_2025.csv → Colab notebook (wildfire_training_colab.py) → artifacts.

## Weather
Frontend → /api/weather/current|forecast → weather_service.py → OpenWeatherMap API → frontend (5-min cache).

## AI Chat
Frontend (live-chat.html) → /api/ai/chat → gemini_service.py → Google Gemini API → frontend.

## Auth
Frontend (login/register) → /api/auth/* → db_users.py → Database (users). OAuth: /api/auth/google|github → oauth_service.py → Google/GitHub → callback → token.

## Admin
Frontend (admin/*) → /api/admin/users → dependencies (admin_only) → db_users.py → Database.