# Wildfire Risk Training - Google Colab Ready
# Resume-friendly: checkpoints every 5% progress to Google Drive
# Run cell by cell in Colab.

# ==================== CELL 1: Setup & Mount Drive ====================
import os, json, pickle, numpy as np, pandas as pd
from sklearn.model_selection import train_test_split, cross_val_score
from sklearn.ensemble import RandomForestClassifier, GradientBoostingClassifier
from sklearn.preprocessing import StandardScaler
from sklearn.metrics import classification_report, roc_auc_score, f1_score, precision_recall_curve
import joblib

try:
    from google.colab import drive
    drive.mount('/content/drive')
    CKPT_DIR = '/content/drive/MyDrive/wildfire_ckpt'
except Exception:
    CKPT_DIR = '/content/wildfire_ckpt'
os.makedirs(CKPT_DIR, exist_ok=True)
print("Checkpoint dir:", CKPT_DIR)

# ==================== CELL 2: Load Data ====================
CSV_PATH = '/content/pakistan_wildfire_2020_2025.csv'  # upload to Colab
df = pd.read_csv(CSV_PATH)
print(df.shape); print(df['fire_occurred'].value_counts())
print(df.head())

# ==================== CELL 3: Feature Engineering ====================
df['date'] = pd.to_datetime(df['date'])
df['month'] = df['date'].dt.month
df['dayofyear'] = df['date'].dt.dayofyear
features = ['latitude','longitude','temperature_c','humidity_percent','ndvi','rainfall_mm',
            'wind_speed_kmh','consecutive_dry_days','month','dayofyear']
X = df[features].fillna(0)
y = df['fire_occurred'].astype(int)
print("Fire rate:", y.mean())

# ==================== CELL 4: Train/Test Split ====================
X_train, X_test, y_train, y_test = train_test_split(X, y, test_size=0.2, stratify=y, random_state=42)
scaler = StandardScaler()
X_train_s = scaler.fit_transform(X_train)
X_test_s = scaler.transform(X_test)
joblib.dump(scaler, f'{CKPT_DIR}/scaler.joblib')
print("Split done")

# ==================== CELL 5: Checkpoint helpers ====================
def ckpt_path(name): return f'{CKPT_DIR}/{name}.pkl'
def save_ckpt(name, obj):
    with open(ckpt_path(name),'wb') as f: pickle.dump(obj, f)
    print(f"Checkpoint saved: {name}")
def load_ckpt(name):
    p = ckpt_path(name)
    if os.path.exists(p):
        with open(p,'rb') as f: return pickle.load(f)
    return None

# ==================== CELL 6: Training with 5% checkpoints ====================
from sklearn.ensemble import RandomForestClassifier
N_TREES = 200
CHUNK = 10  # 5% of 200 = 10 trees per checkpoint
model = load_ckpt('rf_model')
start = 0
if model is not None:
    start = model.n_estimators
    print(f"Resuming from {start} trees")
else:
    model = RandomForestClassifier(n_estimators=0, warm_start=True, class_weight='balanced',
                                   random_state=42, n_jobs=-1)

total = N_TREES
for i in range(start, total, CHUNK):
    model.n_estimators = i + CHUNK
    model.fit(X_train_s, y_train)
    pct = (i+CHUNK)/total*100
    save_ckpt('rf_model', model)
    # eval
    pred = model.predict_proba(X_test_s)[:,1]
    auc = roc_auc_score(y_test, pred)
    print(f"[{pct:.0f}%] trees={model.n_estimators} ROC-AUC={auc:.4f}")

# ==================== CELL 7: Final Evaluation ====================
model = load_ckpt('rf_model')
pred = model.predict_proba(X_test_s)[:,1]
pred_bin = (pred >= 0.5).astype(int)
print(classification_report(y_test, pred_bin))
print("ROC-AUC:", roc_auc_score(y_test, pred))
print("F1:", f1_score(y_test, pred_bin))

# threshold tuning
prec, rec, thr = precision_recall_curve(y_test, pred)
f1s = 2*prec*rec/(prec+rec+1e-9)
best = np.argmax(f1s)
print("Best threshold:", thr[best], "F1:", f1s[best])

# ==================== CELL 8: Save final artifacts ====================
joblib.dump(model, f'{CKPT_DIR}/wildfire_model.joblib')
joblib.dump(scaler, f'{CKPT_DIR}/wildfire_scaler.joblib')
meta = {'features': features, 'best_threshold': float(thr[best]), 'roc_auc': float(roc_auc_score(y_test,pred))}
with open(f'{CKPT_DIR}/wildfire_meta.json','w') as f: json.dump(meta, f, indent=2)
print("Saved all artifacts to", CKPT_DIR)
print(json.dumps(meta, indent=2))