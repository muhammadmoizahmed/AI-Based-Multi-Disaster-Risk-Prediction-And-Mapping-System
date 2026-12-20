# Wildfire Satellite-Image CNN

Training pipeline and live backend/frontend integration for the DisasterGuard
wildfire image model. The web page fetches a live satellite patch for a chosen
location, displays it to the user, and classifies it as pre-fire or post-fire
(burn scar) with the CNN.

## Files

| File | Purpose |
|---|---|
| `backend/ml/wildfire_images.py` | Scans `datasets/wildfire/images`, builds date-block splits, builds/loads the resumable uint8 image cache. |
| `backend/ml/train_wildfire_cnn_images.py` | Resumable TensorFlow/Keras CNN training, evaluation and metadata export. |
| `backend/ml/requirements_wildfire.txt` | Extra packages (`tensorflow==2.15.0`, `numpy<2`, `pillow`, `scikit-learn`). |

## Dataset facts (`datasets/wildfire/images/`)

- `before/`: 50,150 PNGs, label **0** (pre-fire patch)
- `after/`: 50,090 PNGs, label **1** (post-fire / burn-scar patch)
- 100,240 images total, all RGB 256x256 PNG, 124 distinct dates (Jan-Apr and Oct 2020).
- Filenames follow `fire_<id>_<YYYYMMDD>_<before|after>.png`.
- `metadata.csv` has no fire/no-fire label because every sample is a FIRMS fire
  detection; therefore the supervised task is **before vs after** (burn-scar
  detection), with labels taken from the folder names.

## Splits (no same-day leakage)

Chronological **date blocks**, computed automatically as the boundaries closest
to the requested fractions:

| Split | Rows | Dates |
|---|---|---|
| train | 80,421 | 2020-01-01 .. 2020-10-27 |
| val | 10,315 | 2020-10-28 .. 2020-10-29 |
| test | 9,504 | 2020-10-30 .. 2020-10-31 |

All tiles from the same date stay in one split.

## Image cache (resumable)

The first run resizes every PNG to `96x96` (configurable via `--img-size`) and
writes a `uint8` memory-mapped array to
`backend/ml/artifacts/wildfire_cnn/cache_<img_size>/`:

- `images_uint8.npy` - `(N, size, size, 3)` uint8 (~2.8 GB at 96px, ~1.2 GB at 64px)
- `labels.npy`, `split_codes.npy`, `manifest.json`, `cache_meta.json`
- `cache_checkpoint.json` - chunk checkpoint while building (removed when done)

Unreadable images are recorded in `invalid_indices` and excluded from all splits.
The cache is reused while the dataset/split/size signature is unchanged.

## Model (`wildfire_cnn_v1`)

Input: RGB pixels `float32` in `[0, 255]`. The model normalises internally.

1. `Rescaling(1/255)`
2. Augmentation (training only): RandomFlip, RandomRotation(0.03), RandomZoom(0.1)
3. Conv3x3(32)+BN+ReLU+MaxPool -> Conv3x3(64)+BN+ReLU+MaxPool ->
   Conv3x3(128)+BN+ReLU+MaxPool -> Conv3x3(128)+BN+ReLU+MaxPool
4. GlobalAveragePooling -> Dropout(0.3) -> Dense(64, ReLU) -> Dropout(0.2) ->
   Dense(1, sigmoid) named `post_fire_probability`

Output: probability that the patch is an `after` (post-fire) patch. Threshold 0.5.

Training defaults: Adam `1e-3`, batch 64, 20 epochs, BCE loss, model selection on
validation ROC-AUC, LR halved after 2 epochs without improvement (min `1e-5`),
early stopping after 6 epochs without improvement.

## Commands (repo root)

```powershell
pip install -r backend/ml/requirements_wildfire.txt

# Optional: only prepare/validate the image cache first (resumable)
python backend/ml/train_wildfire_cnn_images.py --build-cache-only

# Train (resumes automatically if a session exists)
python backend/ml/train_wildfire_cnn_images.py

# Faster / lower-memory variant on CPU
python backend/ml/train_wildfire_cnn_images.py --img-size 64 --epochs 20

# Restart the session from scratch (keeps the image cache)
python backend/ml/train_wildfire_cnn_images.py --fresh

# Extend a finished run with more epochs
python backend/ml/train_wildfire_cnn_images.py --epochs 30

# Rebuild the image cache
python backend/ml/train_wildfire_cnn_images.py --rebuild-cache
```

Standalone cache CLI: `python backend/ml/wildfire_images.py --build-cache`.

## Resume behaviour

After every epoch the script writes to
`backend/ml/artifacts/wildfire_cnn/<run-name>/` (default `cnn_<img-size>`):

- `last_model.keras` + `session_state.json` - resume checkpoint (epoch, LR, history)
- `best_model.keras` - best validation-AUC model
- `training_history.json` - history after each epoch

If training stops for any reason (Ctrl+C, crash, shutdown), rerun the exact same
command and it continues from the next epoch. The image cache build is resumable
in the same way. `session_state.json` is the commit point; a config or cache
signature change refuses to resume (use `--fresh` or a new `--run-name`).

## Final outputs (when the epoch loop ends or early-stops)

- `evaluation_metrics.json` - test accuracy, precision, recall, F1, ROC-AUC, PR-AUC, confusion matrix
- `test_predictions.npz` - test probabilities, labels and cache row indices
- `model_metadata.json` - architecture, input/output contract, dataset split, config, metrics, artifact names

## Backend integration (implemented)

| File | Purpose |
|---|---|
| `backend/services/wildfire_service.py` | Loads `best_model.keras` (lazy, thread-safe), preprocesses uploaded/fetched images to 96×96 RGB float32 `[0,255]`, runs inference, maps probability to risk level/confidence, sanitises optional satellite context. |
| `backend/services/wildfire_satellite.py` | Live satellite patch fetch (Esri World Imagery tile stitching + cache), place search (OpenStreetMap Nominatim), recent wildfire events (NASA EONET). |
| `backend/routes/wildfire.py` | API routes under `/api/wildfire`. |
| `backend/database/db_wildfire.py` | Prediction history (`wildfire_predictions`): stores image metadata plus optional satellite context (`latitude`, `longitude`, `source`, `zoom`, `patch_km`, ...). Shared DB when reachable, otherwise local SQLite fallback `backend/database/wildfire_predictions.db`. Disable with `WILDFIRE_STORE_PREDICTIONS=false`. |
| `backend/tests/test_wildfire.py` | Service + API tests for inference and history. |
| `backend/tests/test_wildfire_satellite.py` | Network-free tests for tile math, imagery stitching, geocode/EONET parsing and satellite API routes. |
| `frontend/pages/wildfire.html` | Pakistan-only earthquake-style dashboard: live satellite photo + CNN burn-scar check hero card, model stat cards (ROC-AUC, PR-AUC, accuracy, test photos), burn-scar match line chart + result doughnut from stored checks, model details/performance, Pakistan fire reports map (NASA EONET) with recent list, collapsible advanced options (picker map, place search, patch size, upload) and prediction history table. |

### Satellite image workflow (implemented)

1. The page opens with the city from `?city=`, else the shared location
   remembered/detected by `DisasterLocation` (same as the Earthquake page), else
   the fallback city **Karachi, Sindh**. That city is geocoded to coordinates and
   its satellite patch is fetched immediately, so the user sees a photo without
   doing anything else.
2. The top city search box focuses into the full Pakistan city list (150+
   cities). Picking a city (or pressing **Refresh**) updates the shared selected
   location, moves the picker map/marker to that city, fetches a fresh satellite
   patch and clears the previous result. Results are stored and shared with the
   other disaster pages.
3. The dashboard stats, model details and performance cards are loaded live from
   `GET /api/wildfire/model-info`; the line chart and doughnut come from the
   stored prediction history (`GET /api/wildfire/predictions`), so nothing on
   the page is hard-coded demo data.
4. More location controls live inside the collapsed **More options** section:
   click/drag on the **Esri World Imagery** picker map (bounded to Pakistan),
   search any place in Pakistan (Nominatim geocode with `countrycodes=pk`),
   change the `patch_km` area size, upload a local photo, or click a recent fire
   report marker on the Pakistan-only NASA EONET map (its popup has a "Check
   this place" button). Non-Pakistani cities are rejected/ignored.
5. `GET /api/wildfire/satellite` downloads the required 256×256 XYZ tiles for
   the chosen `patch_km` (auto zoom from ground resolution, zoom 8-18), stitches
   and crops them server-side into a 256×256 RGB PNG, and returns it as a
   `data:image/png;base64,...` URL along with location/zoom/ground-resolution/
   bounding-box metadata. Tiles are cached in memory (LRU, 512 tiles).
6. The page displays the fetched satellite image, its area label and attribution.
7. The big English-only **Check Fire Damage** button posts the fetched PNG plus
   optional satellite context form fields to `POST /api/wildfire/predict`. The
   result appears in simple English wording (e.g. "Old burn mark found") in the
   hero card, and the stored history row includes that location/source context.
8. A user can still upload a local PNG/JPEG/WebP patch from **More options**
   instead; uploaded files are analysed without satellite context.
9. The result wording and footer disclaimers clearly state that this only checks
   for old burn marks in the photo and is **not** a future fire warning.

### API endpoints

| Method | Path | Description |
|---|---|---|
| `GET` | `/api/wildfire/model-info` | Model contract, test metrics, dataset split summary and artifact status. |
| `GET` | `/api/wildfire/satellite?lat=&lon=&patch_km=2.5&zoom=` | Fetch/stitch a live Esri World Imagery patch. `patch_km` 0.5-20 (default 2.5), optional `zoom` 8-18. Returns PNG `data_url` + `imagery` + `location` + `disclaimer`. |
| `GET` | `/api/wildfire/geocode?q=` | Place search in Pakistan (Nominatim with `countrycodes=pk`, 2-120 chars); returns up to 5 matching coordinates (cached). |
| `GET` | `/api/wildfire/events?limit=20&days=60` | Recent wildfire events from NASA EONET filtered to the Pakistan bounding box (`limit` 1-50, `days` 1-365; cached 5 min). |
| `POST` | `/api/wildfire/predict` | `multipart/form-data` with field `file` (PNG/JPEG/WebP/BMP/TIFF, max 10 MB) and optional satellite context fields `latitude`, `longitude`, `source`, `source_label`, `patch_km`, `zoom`, `attribution`, `imagery_date`. |
| `GET` | `/api/wildfire/predictions?limit=20` | Recent stored predictions (newest first), including `satellite` metadata when available. |

`GET /api/wildfire/satellite` response (abridged):

```json
{
  "success": true,
  "image": {
    "data_url": "data:image/png;base64,...",
    "filename": "satellite_31.4180_73.0790_z14.png",
    "content_type": "image/png",
    "width": 256,
    "height": 256,
    "bytes": 144103
  },
  "imagery": {
    "source": "esri_world_imagery",
    "source_label": "Esri World Imagery",
    "attribution": "Tiles © Esri — Source: Esri, Maxar, Earthstar Geographics, and the GIS User Community",
    "fetched_at": "2026-12-21T00:00:00+00:00"
  },
  "location": {
    "latitude": 31.418,
    "longitude": 73.079,
    "patch_km": 2.5,
    "actual_patch_km": 2.087,
    "zoom": 14,
    "ground_resolution_m": 8.15,
    "bbox": {"north": 31.427345, "south": 31.408594, "west": 73.068008, "east": 73.089981}
  },
  "disclaimer": "Image is fetched live from Esri World Imagery map tiles. Imagery capture dates vary by location."
}
```

`POST /api/wildfire/predict` response (abridged):

```json
{
  "success": true,
  "model": {"name": "wildfire_cnn_images", "version": "1.0.0", "input_size": [96, 96], "threshold": 0.5},
  "prediction": {
    "post_fire_probability": 0.97,
    "burn_scar_detected": true,
    "label": "post_fire",
    "risk_score": 97,
    "risk_level": "extreme",
    "confidence": 0.97,
    "threshold_used": 0.5
  },
  "input": {
    "filename": "satellite_31.4180_73.0790_z14.png",
    "width": 256,
    "height": 256,
    "resized_to": [96, 96],
    "satellite": {
      "latitude": 31.418,
      "longitude": 73.079,
      "patch_km": 2.5,
      "zoom": 14.0,
      "source": "esri_world_imagery",
      "source_label": "Esri World Imagery",
      "attribution": "Tiles © Esri — Source: Esri, Maxar, Earthstar Geographics, and the GIS User Community"
    }
  },
  "interpretation": "...",
  "disclaimer": "..."
}
```

Error codes: `413` image too large, `415` unsupported content type, `422`
unreadable/too-small image, empty upload, invalid coordinates/`patch_km`/`zoom`
or search text, `502` satellite/geocode/EONET upstream unavailable, `503`
model artifacts missing.

Other behavior:

- `best_model.keras` is preferred; `last_model.keras` is a fallback.
- `WILDFIRE_MODEL_DIR` overrides the run folder (default `cnn_96`, else newest `cnn_*` run with metadata).
- `WILDFIRE_MODEL_FILE` overrides the model filename.
- `WILDFIRE_MAX_UPLOAD_MB` overrides the 10 MB upload limit.
- The model is preloaded on FastAPI startup and its version is included in `/ready`.
- `frontend/pages/wildfire.html` calls the API directly; the "Risk level" shown is
  burn-scar probability severity, not a future fire forecast.
- Imagery source: Esri World Imagery (`server.arcgisonline.com`). Events: NASA
  EONET v3, filtered to the Pakistan bounding box (`lat 23.5-37.5, lon
  60.5-78.5`). Place search: OpenStreetMap Nominatim with `countrycodes=pk`.
  All are free, key-less upstreams; please keep attribution visible when reusing
  the page.

### Tests

```powershell
python -m pytest backend/tests/test_wildfire.py backend/tests/test_wildfire_satellite.py -q
```

## Notes / limitations

- The label is `before` vs `after` (burn-scar presence), not a future fire-risk
  label; treat the output as image-based post-fire/burn-scar probability.
- Splits are temporal (Oct 28-29 val, Oct 30-31 test), so test metrics measure
  generalisation to later dates.
- `metadata.csv` (25,139 rows) is older and covers only the first image batch; it
  is not used for labels. Training scans the actual image files.
- Native Windows TensorFlow 2.15 runs on CPU; use WSL2 for GPU training if needed.
- **Domain shift / honest expectations:** the model was trained on 2020
  before/after patches from the wildfire dataset. Live Esri World Imagery has
  different sensors, seasons, regions and capture dates, so predictions on
  arbitrary locations can be inconsistent or unreliable; use the result as a
  rough burn-scar screening signal, not ground truth or a future fire forecast.
  The UI and API disclaimers state this.
- Esri World Imagery tile capture dates vary by location and are not exposed by
  the tile endpoint; the page shows that caveat instead of claiming a date.
- NASA EONET lists recently reported wildfire events (often prescribed fires
  outside Pakistan); the backend asks for a large global batch and filters to
  Pakistan, so "recent" depends on the selected `days` window. EONET rarely
  reports fires inside Pakistan, so the map usually shows "No recent fire
  reports in Pakistan right now."
- Tile/geocode/event caches are per-process in-memory; restarting the server
  clears them.
