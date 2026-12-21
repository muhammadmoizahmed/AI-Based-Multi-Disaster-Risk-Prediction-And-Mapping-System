# %% [markdown]
# # Wildfire CNN — Burn / Change Detector (Google Colab, TPU ya GPU)
#
# **Dataset**: `before` (fire se pehle) + `after` (fire ke baad) Sentinel-2 RGB pairs (256x256).
# **Model**: Siamese MobileNetV2 — do images leta hai aur batata hai ke inke beech fire/burn change hua ya nahi.
#
# **Resume-safe**: total training steps ke har **2%** par checkpoint Google Drive par jata hai.
# Colab disconnect ho jaye to notebook dobara top se chalao — jahan chhora tha wahan se continue hoga.
#
# ---
# ## Pehle ye setup karo (ek dafa)
#
# 1. **Runtime → Change runtime type → TPU** (ya GPU). TPU na mile to GPU bhi chalega.
# 2. Drive par yeh structure banao:
#
# ```
# MyDrive/DisasterGuard/wildfire/raw/
#     metadata.csv
#     before/*.png      (ya before.zip / after.zip)
#     after/*.png       (ya before.zip / after.zip)
# ```
#
# 3. Cell 1 ki values check karo → phir cells 1 se 13 tak order mein chalao.
#
# ## Output (Drive `DisasterGuard/wildfire/model/`)
# `wildfire_cnn.keras`, `wildfire_cnn.tflite`, `labels.json`, `model_metadata.json`,
# `eval_metrics.json`, `training_history.csv`, `confusion_matrix.png`, aur download ke liye zip.
#
# > **Note**: is dataset mein sirf fire events hain (koi "no fire" images nahi), is liye model
# > **before/after change** seekhta hai — negative pairs doosri jagah ke pre-fire images se bante hain.


# %%
# ============================================================
# CELL 1 — CONFIG  (sirf yahan values badalni hain)
# ============================================================
import os, sys, io, json, math, glob, time, random, hashlib, shutil, zipfile
from pathlib import Path

TASK = "change"          # is dataset ke liye sirf "change" supported hai

IMG_SIZE      = 224      # model input
STORE_SIZE    = 256      # TFRecord mein image is size par save hogi (native 256)
GLOBAL_BATCH  = 128      # TPU ke liye 8 ka multiple hona chahiye
EPOCHS        = 40
LEARNING_RATE = 3e-4
PRETRAINED    = True     # ImageNet weights; internet na ho to khud False ho jayega
UNFREEZE_LAST = 60       # backbone ki aakhri kitni layers fine-tune hongi (0 = frozen)
CKPT_PERCENT  = 0.02     # har 2% steps par checkpoint
VAL_FRACTION  = 0.15
SHARD_SIZE    = 1000     # har TFRecord shard mein kitne pairs
USE_TPU       = True
SEED          = 42

# Drive par yeh structure rakho:
#   MyDrive/DisasterGuard/wildfire/raw/metadata.csv
#   MyDrive/DisasterGuard/wildfire/raw/before/*.png
#   MyDrive/DisasterGuard/wildfire/raw/after/*.png
# (ya raw/ ke andar before+after wali zip(s) rakho — cell 3 khud extract kar lega)
DRIVE_DIR = "/content/drive/MyDrive/DisasterGuard/wildfire"
LOCAL_DIR = "/content/wildfire"     # fast local SSD (session ke saath delete hota hai)

IS_COLAB = ("google.colab" in sys.modules) or Path("/content").exists()

# local smoke-test ke liye override hook (Colab mein isse ignore karo)
globals().update(globals().get("CFG_OVERRIDES") or {})

DRIVE_RAW  = Path(DRIVE_DIR) / "raw"
DRIVE_TFR  = Path(DRIVE_DIR) / "tfrecords"
DRIVE_CKPT = Path(DRIVE_DIR) / "checkpoints"
DRIVE_OUT  = Path(DRIVE_DIR) / "model"

LOCAL_RAW  = Path(LOCAL_DIR) / "raw"
LOCAL_TFR  = Path(LOCAL_DIR) / "tfrecords"
LOCAL_CKPT = Path(LOCAL_DIR) / "checkpoints"
LOCAL_RUN  = Path(LOCAL_DIR) / "run"
LOCAL_IMG  = LOCAL_RAW / "images"

random.seed(SEED)

# %% [markdown]
# ## Cell 2 — Drive mount + folders

# %%
# ============================================================
# CELL 2 — Mount Drive + create folders + check disk
# ============================================================
if IS_COLAB:
    from google.colab import drive
    drive.mount("/content/drive", force_remount=False)

for d in (DRIVE_RAW, DRIVE_TFR, DRIVE_CKPT, DRIVE_OUT,
          LOCAL_RAW, LOCAL_TFR, LOCAL_CKPT, LOCAL_RUN):
    d.mkdir(parents=True, exist_ok=True)

total_b, used_b, free_b = shutil.disk_usage("/content" if Path("/content").exists() else LOCAL_DIR)
print(f"Local disk: {free_b/1e9:.1f} GB free of {total_b/1e9:.1f} GB")
if free_b < 15e9:
    print("WARNING: local disk kam hai. Kam se kam ~15 GB chahiye (TFRecords).")

print("Drive root:", DRIVE_DIR)
print("Local root:", LOCAL_DIR)

# %% [markdown]
# ## Cell 3 — Dataset ko Drive se local disk par laao
#
# Drive-mounted path se 100k chhoti files parhna **bohat slow** hai, is liye:
# 1. Drive se zip(s) `/content` par copy
# 2. wahan extract
# 3. training local path se hogi

# %%
# ============================================================
# CELL 3 — Sync images from Drive -> local SSD
# ============================================================
import pandas as pd

META = LOCAL_RAW / "metadata.csv"

def _find_zips():
    return sorted(glob.glob(str(DRIVE_RAW / "*.zip"))) + sorted(glob.glob(str(DRIVE_RAW / "parts" / "*.zip")))

def sync_dataset():
    """metadata.csv + before/ + after/ ko LOCAL_IMG par available karta hai."""
    before_dir, after_dir = LOCAL_IMG / "before", LOCAL_IMG / "after"
    before_dir.mkdir(parents=True, exist_ok=True)
    after_dir.mkdir(parents=True, exist_ok=True)

    # 1) metadata.csv
    if not META.exists():
        src = DRIVE_RAW / "metadata.csv"
        if not src.exists():
            raise FileNotFoundError(
                f"metadata.csv nahi mila. Drive par rakho: {src}"
            )
        shutil.copy2(src, META)
        print("metadata.csv copied")

    # 2) images already local?
    n_before = len(list(before_dir.glob("*.png")))
    n_after  = len(list(after_dir.glob("*.png")))
    print(f"Local images -> before: {n_before}, after: {n_after}")

    if n_before >= 100 and n_after >= 100:
        print("Images already local, skip copy.")
        return

    # 3) zips -> local -> extract
    zips = _find_zips()
    if zips:
        print(f"{len(zips)} zip(s) mili, extract ho rahi hain...")
        for z in zips:
            local_zip = Path("/content") / Path(z).name
            if not local_zip.exists():
                print("  copying", Path(z).name)
                shutil.copy2(z, local_zip)
            with zipfile.ZipFile(local_zip) as zf:
                zf.extractall(LOCAL_RAW)
            print("  extracted", Path(z).name)
            local_zip.unlink(missing_ok=True)
    else:
        # 4) fallback: direct folder copy (slow, lekin kaam karega)
        print("Koi zip nahi mili -> Drive folder se direct copy (slow)...")
        for kind in ("before", "after"):
            src, dst = DRIVE_RAW / kind, LOCAL_IMG / kind
            files = sorted(src.glob("*.png"))
            for i, f in enumerate(files, 1):
                target = dst / f.name
                if not target.exists():
                    shutil.copy2(f, target)
                if i % 2000 == 0:
                    print(f"  {kind}: {i}/{len(files)}")

    # 5) zips ke andar alag folder level ho sakta hai -> flatten
    for kind in ("before", "after"):
        dst = LOCAL_IMG / kind
        for f in dst.rglob("*.png"):
            if f.parent != dst:
                shutil.move(str(f), str(dst / f.name))
    print("Final:", len(list(before_dir.glob('*.png'))), "before,",
          len(list(after_dir.glob('*.png'))), "after")

if IS_COLAB:
    sync_dataset()
else:
    META = Path("datasets/wildfire/images/metadata.csv")
    LOCAL_IMG = Path("datasets/wildfire/images")
    print("Local mode:", META)

# %% [markdown]
# ## Cell 4 — Pairs banao, train/val split, aur "negative" pairs assign karo
#
# Har fire event ke liye:
# - **positive** pair = `(before, after)`  -> label **1** (burn hua)
# - **negative** pair = `(before, doosri jagah ka before)` -> label **0** (koi change nahi)
#
# Negative pair kisi doosre location ka pre-fire image hota hai, is liye model
# sirf "fire hua ya nahi" wala visual change seekhta hai, na ke location ya date.

# %%
# ============================================================
# CELL 4 — Build pair plan (train/val split + negatives)
# ============================================================
PLAN_PATH = LOCAL_RUN / "plan.json"

def _basename(p):
    return os.path.basename(str(p).replace("\\", "/"))

def build_plan():
    df = pd.read_csv(META)
    df = df[df["status"] == "paired"].copy()
    df["before"] = df["before_image"].map(_basename)
    df["after"]  = df["after_image"].map(_basename)

    rows = []
    for r in df.itertuples(index=False):
        b = LOCAL_IMG / "before" / r.before
        a = LOCAL_IMG / "after" / r.after
        if b.exists() and a.exists():
            rows.append({
                "sid": r.sample_id,
                "lat": float(r.latitude),
                "lon": float(r.longitude),
                "before": str(b),
                "after": str(a),
            })

    # deterministic split by sample id hash -> resume par same split
    def bucket(sid):
        return int(hashlib.md5(sid.encode()).hexdigest(), 16) % 1000 / 1000.0

    for r in rows:
        r["split"] = "val" if bucket(r["sid"]) < VAL_FRACTION else "train"

    # purane timestamp wale negatives: "other before" = same-year kisi doosri jagah ka before
    by_split = {"train": [r for r in rows if r["split"] == "train"],
                "val":   [r for r in rows if r["split"] == "val"]}

    for split, group in by_split.items():
        n = len(group)
        for i, r in enumerate(group):
            chosen = None
            for step in range(1, n):
                cand = group[(i + n // 3 + step) % n]
                if cand["sid"] == r["sid"]:
                    continue
                if abs(cand["lat"] - r["lat"]) + abs(cand["lon"] - r["lon"]) > 0.5:
                    chosen = cand
                    break
            r["other"] = chosen["before"] if chosen else group[(i + 1) % n]["before"]

    plan = {"train": by_split["train"], "val": by_split["val"]}
    PLAN_PATH.write_text(json.dumps(plan, indent=1))
    print(f"pairs -> train: {len(plan['train'])}, val: {len(plan['val'])}")
    return plan

PLAN = build_plan() if not PLAN_PATH.exists() else json.loads(PLAN_PATH.read_text())
N_TRAIN, N_VAL = len(PLAN["train"]), len(PLAN["val"])
print("N_TRAIN:", N_TRAIN, " N_VAL:", N_VAL)

# %% [markdown]
# ## Cell 5 — TFRecords banao (ek hi baar, phir Drive se reuse hoti hain)
#
# 100k PNG files ko har session par parhna slow hai. Is liye ek dafa
# JPEG-encoded TFRecord shards banate hain (~4 GB) aur Drive par rakh dete hain.
# Process **resumable** hai: shard ban ke Drive par chala jata hai, dobara nahi banta.

# %%
# ============================================================
# CELL 5 — Build TFRecord shards (resumable)
# ============================================================
import tensorflow as tf
from PIL import Image

print("TF", tf.__version__)

def _jpeg_bytes(path):
    with Image.open(path) as im:
        im = im.convert("RGB")
        if im.size != (STORE_SIZE, STORE_SIZE):
            im = im.resize((STORE_SIZE, STORE_SIZE), Image.Resampling.BILINEAR)
        buf = io.BytesIO()
        im.save(buf, format="JPEG", quality=92)
    return buf.getvalue()

def _feat(b):
    return tf.train.Feature(bytes_list=tf.train.BytesList(value=[b]))

def _copy_to_drive(path, split):
    dst = DRIVE_TFR / split / Path(path).name
    tmp = dst.with_suffix(".tmp")
    shutil.copy2(path, tmp)
    tmp.replace(dst)

def build_split(split):
    local = LOCAL_TFR / split
    drive = DRIVE_TFR / split
    local.mkdir(parents=True, exist_ok=True)
    drive.mkdir(parents=True, exist_ok=True)

    manifest_p = local / "manifest.json"
    manifest = json.loads(manifest_p.read_text()) if manifest_p.exists() else {"done": {}}

    items = PLAN[split]
    n_shards = math.ceil(len(items) / SHARD_SIZE)
    t0 = time.time()

    for s in range(n_shards):
        name = f"part-{s:05d}.tfrecord"
        chunk = items[s * SHARD_SIZE:(s + 1) * SHARD_SIZE]
        if manifest["done"].get(name):
            continue
        if (local / name).exists() and (local / name).stat().st_size > 0:
            manifest["done"][name] = len(chunk)
            manifest_p.write_text(json.dumps(manifest))
            continue
        if (drive / name).exists():
            shutil.copy2(drive / name, local / name)
            manifest["done"][name] = len(chunk)
            manifest_p.write_text(json.dumps(manifest))
            print(f"  [{split}] {name} Drive se mil gaya")
            continue

        tmp = local / (name + ".tmp")
        with tf.io.TFRecordWriter(str(tmp)) as w:
            for r in chunk:
                ex = tf.train.Example(features=tf.train.Features(feature={
                    "before": _feat(_jpeg_bytes(r["before"])),
                    "after":  _feat(_jpeg_bytes(r["after"])),
                    "other":  _feat(_jpeg_bytes(r["other"])),
                    "sid":    _feat(r["sid"].encode()),
                }))
                w.write(ex.SerializeToString())
        tmp.replace(local / name)
        _copy_to_drive(local / name, split)
        manifest["done"][name] = len(chunk)
        manifest_p.write_text(json.dumps(manifest))

        done = s + 1
        elapsed = time.time() - t0
        eta = elapsed / done * (n_shards - done)
        print(f"  [{split}] {done}/{n_shards} shards  ({eta/60:.1f} min left)")

    return sum(manifest["done"].values())

if IS_COLAB:
    n_tr = build_split("train")
    n_va = build_split("val")
    print("TFRecords ready -> train:", n_tr, "val:", n_va)
else:
    print("Local mode: TFRecords skip (smoke test cell 6+ use karega)")

# %% [markdown]
# ## Cell 6 — TFRecords ko local SSD par copy karo

# %%
# ============================================================
# CELL 6 — Copy TFRecords Drive -> local
# ============================================================
def sync_tfrecords():
    for split in ("train", "val"):
        local = LOCAL_TFR / split
        drive = DRIVE_TFR / split
        local.mkdir(parents=True, exist_ok=True)
        if not drive.exists():
            continue
        for f in sorted(drive.glob("part-*.tfrecord")):
            dst = local / f.name
            if not dst.exists() or dst.stat().st_size != f.stat().st_size:
                shutil.copy2(f, dst)
        n = len(list(local.glob("part-*.tfrecord")))
        size = sum(x.stat().st_size for x in local.glob("part-*.tfrecord")) / 1e9
        print(f"  {split}: {n} shards, {size:.2f} GB local")

if IS_COLAB:
    sync_tfrecords()

# %% [markdown]
# ## Cell 7 — TPU / GPU strategy

# %%
# ============================================================
# CELL 7 — Distribution strategy (TPU agar available ho)
# ============================================================
def get_strategy(use_tpu=USE_TPU):
    if use_tpu:
        try:
            resolver = tf.distribute.cluster_resolver.TPUClusterResolver()
            tf.config.experimental_connect_to_cluster(resolver)
            tf.tpu.experimental.initialize_tpu_system(resolver)
            print("TPU yay! devices:", tf.config.list_logical_devices("TPU"))
            return tf.distribute.TPUStrategy(resolver)
        except Exception as e:
            print("TPU available nahi hai -> fallback:", type(e).__name__, str(e)[:160])

    gpus = tf.config.list_physical_devices("GPU")
    if gpus:
        for g in gpus:
            try:
                tf.config.experimental.set_memory_growth(g, True)
            except Exception:
                pass
        print("GPU:", gpus)
        return tf.distribute.MirroredStrategy()

    print("Sirf CPU mila (slow).")
    return tf.distribute.get_strategy()

STRATEGY = get_strategy()
N_REPLICAS = STRATEGY.num_replicas_in_sync
print("Replicas:", N_REPLICAS)

if GLOBAL_BATCH % N_REPLICAS != 0:
    GLOBAL_BATCH = max(N_REPLICAS, (GLOBAL_BATCH // N_REPLICAS) * N_REPLICAS)
    print(f"GLOBAL_BATCH adjusted -> {GLOBAL_BATCH}")

# %% [markdown]
# ## Cell 8 — tf.data pipeline (multi-replica safe)

# %%
# ============================================================
# CELL 8 — Dataset pipeline
# ============================================================
AUTOTUNE = tf.data.AUTOTUNE

FEATURES = {
    "before": tf.io.FixedLenFeature([], tf.string),
    "after":  tf.io.FixedLenFeature([], tf.string),
    "other":  tf.io.FixedLenFeature([], tf.string),
    "sid":    tf.io.FixedLenFeature([], tf.string),
}

def _parse(rec):
    ex = tf.io.parse_single_example(rec, FEATURES)
    return ex["before"], ex["after"], ex["other"]

def _decode(img, size):
    x = tf.io.decode_jpeg(img, channels=3)
    x = tf.image.convert_image_dtype(x, tf.float32)          # [0,1]
    return tf.image.resize(x, (size, size), antialias=True)

def _augment_pair(a, b):
    """before/after par SAME geometric transform, alag photometric."""
    # random crop (scale 0.75 - 1.0), same box for both
    s = tf.random.uniform([], 0.75, 1.0)
    h = tf.cast(tf.cast(STORE_SIZE, tf.float32) * s, tf.int32)
    y = tf.random.uniform([], 0, STORE_SIZE - h + 1, dtype=tf.int32)
    x = tf.random.uniform([], 0, STORE_SIZE - h + 1, dtype=tf.int32)
    a = tf.image.crop_to_bounding_box(a, y, x, h, h)
    b = tf.image.crop_to_bounding_box(b, y, x, h, h)

    # same flip decisions for both images
    a, b = tf.cond(tf.random.uniform([]) > 0.5,
                   lambda: (tf.image.flip_left_right(a), tf.image.flip_left_right(b)),
                   lambda: (a, b))
    a, b = tf.cond(tf.random.uniform([]) > 0.5,
                   lambda: (tf.image.flip_up_down(a), tf.image.flip_up_down(b)),
                   lambda: (a, b))

    # per-image photometric jitter
    a = tf.image.random_brightness(a, 0.10)
    b = tf.image.random_brightness(b, 0.10)
    a = tf.image.random_contrast(a, 0.90, 1.10)
    b = tf.image.random_contrast(b, 0.90, 1.10)
    return a, b

def clip01(x):
    return tf.clip_by_value(x, 0.0, 1.0)

def _prep(rec, training):
    raw_b, raw_a, raw_o = _parse(rec)
    if training:
        # same crop/flip for before+after, phir 224 par resize
        b = _decode(raw_b, STORE_SIZE)
        a = _decode(raw_a, STORE_SIZE)
        o = _decode(raw_o, STORE_SIZE)
        b, a = _augment_pair(b, a)
        b = tf.image.resize(b, (IMG_SIZE, IMG_SIZE))
        a = tf.image.resize(a, (IMG_SIZE, IMG_SIZE))
        o = tf.image.resize(o, (IMG_SIZE, IMG_SIZE))
        return clip01(b), clip01(a), clip01(o)

    b = _decode(raw_b, IMG_SIZE)
    a = _decode(raw_a, IMG_SIZE)
    o = _decode(raw_o, IMG_SIZE)
    return b, a, o

def _to_model(pair, label):
    b, a = pair
    b = tf.keras.applications.mobilenet_v2.preprocess_input(b * 255.0)
    a = tf.keras.applications.mobilenet_v2.preprocess_input(a * 255.0)
    return {"before": b, "after": a}, label

def make_ds(split, training):
    files = sorted(glob.glob(str(LOCAL_TFR / split / "part-*.tfrecord")))
    if not files:
        raise FileNotFoundError(
            f"{split} TFRecords nahi mile ({LOCAL_TFR/split}). Cell 5 chalao."
        )
    ds = tf.data.TFRecordDataset(files, num_parallel_reads=min(8, len(files)))
    if training:
        ds = ds.shuffle(4096, seed=SEED, reshuffle_each_iteration=True)

    def base_map(rec):
        return _prep(rec, training)

    def pos_map(b, a, o):
        return (b, a), tf.constant(1.0, tf.float32)

    def neg_map(b, a, o):
        return (b, o), tf.constant(0.0, tf.float32)

    base = ds.map(base_map, num_parallel_calls=AUTOTUNE)
    pos = base.map(pos_map, num_parallel_calls=AUTOTUNE)
    neg = base.map(neg_map, num_parallel_calls=AUTOTUNE)

    ds = tf.data.Dataset.sample_from_datasets([pos, neg], weights=[0.5, 0.5], seed=SEED)
    ds = ds.map(_to_model, num_parallel_calls=AUTOTUNE)
    if training:
        ds = ds.repeat()
    ds = ds.batch(GLOBAL_BATCH, drop_remainder=True).prefetch(AUTOTUNE)
    return ds

if IS_COLAB or (LOCAL_TFR / "train").exists():
    TRAIN_DS = make_ds("train", True)
    VAL_DS = make_ds("val", False)
    STEPS_PER_EPOCH = max(1, (2 * N_TRAIN) // GLOBAL_BATCH)
    VAL_STEPS = max(1, (2 * N_VAL) // GLOBAL_BATCH)
    TOTAL_STEPS = STEPS_PER_EPOCH * EPOCHS
    SAVE_EVERY = max(1, int(round(TOTAL_STEPS * CKPT_PERCENT)))
    print(f"steps/epoch={STEPS_PER_EPOCH} total={TOTAL_STEPS} "
          f"checkpoint every {SAVE_EVERY} steps (~{SAVE_EVERY/STEPS_PER_EPOCH:.2f} epoch)")

# %% [markdown]
# ## Cell 9 — Model (Siamese MobileNetV2)

# %%
# ============================================================
# CELL 9 — Model
# ============================================================
def build_model():
    L = tf.keras.layers

    inp_b = tf.keras.Input((IMG_SIZE, IMG_SIZE, 3), name="before")
    inp_a = tf.keras.Input((IMG_SIZE, IMG_SIZE, 3), name="after")

    weights = "imagenet" if PRETRAINED else None
    try:
        backbone = tf.keras.applications.MobileNetV2(
            input_shape=(IMG_SIZE, IMG_SIZE, 3), include_top=False, weights=weights
        )
    except Exception as e:
        print("ImageNet weights load nahi hue, scratch se train hoga:", str(e)[:120])
        backbone = tf.keras.applications.MobileNetV2(
            input_shape=(IMG_SIZE, IMG_SIZE, 3), include_top=False, weights=None
        )

    backbone.trainable = UNFREEZE_LAST > 0
    if UNFREEZE_LAST > 0:
        for layer in backbone.layers[:-UNFREEZE_LAST]:
            layer.trainable = False
    for layer in backbone.layers:
        if isinstance(layer, L.BatchNormalization):
            layer.trainable = False   # BN stats freeze (TPU + small batch stability)

    def embed(x):
        return L.GlobalAveragePooling2D()(backbone(x, training=False))

    fb, fa = embed(inp_b), embed(inp_a)
    # squared difference (Lambda layer ki zaroorat nahi -> model safely reload/convert hota hai)
    d = L.Subtract()([fb, fa])
    d = L.Multiply()([d, d])

    x = L.Concatenate()([fb, fa, d])
    x = L.Dense(256, activation="relu")(x)
    x = L.Dropout(0.3)(x)
    x = L.Dense(64, activation="relu")(x)
    out = L.Dense(1, activation="sigmoid", dtype="float32", name="burn_prob")(x)

    return tf.keras.Model([inp_b, inp_a], out, name="wildfire_siamese_mobilenetv2")

with STRATEGY.scope():
    MODEL = build_model()
    MODEL.compile(
        optimizer=tf.keras.optimizers.Adam(LEARNING_RATE, clipnorm=1.0),
        loss=tf.keras.losses.BinaryCrossentropy(),
        metrics=[
            tf.keras.metrics.BinaryAccuracy(name="acc"),
            tf.keras.metrics.AUC(name="auc"),
            tf.keras.metrics.Precision(name="precision"),
            tf.keras.metrics.Recall(name="recall"),
        ],
    )
MODEL.summary()

# %% [markdown]
# ## Cell 10 — Checkpointing (har 2% steps) + resume

# %%
# ============================================================
# CELL 10 — Checkpoint callback + resume
# ============================================================
STATE_PATH = LOCAL_CKPT / "train_state.json"
LAST_CKPT  = LOCAL_CKPT / "last.keras"
BEST_CKPT  = LOCAL_CKPT / "best.keras"

class PctCheckpoint(tf.keras.callbacks.Callback):
    """Har `every_steps` par model + state Drive aur local dono par save karta hai."""

    def __init__(self, every_steps, state_path, last_path, drive_ckpt):
        super().__init__()
        self.every = every_steps
        self.state_path = Path(state_path)
        self.last_path = Path(last_path)
        self.drive = Path(drive_ckpt)
        self.gstep = 0
        self.epoch_done = 0
        self.best_auc = -1.0

        if self.state_path.exists():
            st = json.loads(self.state_path.read_text())
            self.gstep = int(st.get("global_step", 0))
            self.epoch_done = int(st.get("epoch", 0))
            self.best_auc = float(st.get("best_val_auc", -1.0))

    def _write_state(self):
        st = {"global_step": self.gstep, "epoch": self.epoch_done,
              "best_val_auc": self.best_auc, "every_steps": self.every,
              "img_size": IMG_SIZE, "task": TASK, "saved_at": time.strftime("%Y-%m-%d %H:%M:%S")}
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.state_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(st, indent=2))
        tmp.replace(self.state_path)
        try:
            shutil.copy2(self.state_path, self.drive / "train_state.json")
        except Exception as e:
            print("state copy warn:", e)

    def _save(self, tag=""):
        tmp = self.last_path.parent / ("last_tmp.keras")
        self.model.save(tmp)
        tmp.replace(self.last_path)
        try:
            shutil.copy2(self.last_path, self.drive / "last.keras")
        except Exception as e:
            print("ckpt copy warn:", e)
        self._write_state()
        print(f"  [ckpt {tag}] step={self.gstep} epoch={self.epoch_done} auc={self.best_auc:.4f}")

    def on_train_batch_end(self, batch, logs=None):
        self.gstep += 1
        if self.gstep % self.every == 0:
            self._save("2%")

    def on_epoch_end(self, epoch, logs=None):
        self.epoch_done = epoch + 1
        auc = float((logs or {}).get("val_auc", -1.0))
        if auc > self.best_auc:
            self.best_auc = auc
            tmp = BEST_CKPT.parent / "best_tmp.keras"
            self.model.save(tmp)
            tmp.replace(BEST_CKPT)
            try:
                shutil.copy2(BEST_CKPT, self.drive / "best.keras")
            except Exception as e:
                print("best copy warn:", e)
        self._save("epoch")

# agar local checkpoint nahi hai lekin Drive par hai -> restore
if not LAST_CKPT.exists() and (DRIVE_CKPT / "last.keras").exists():
    shutil.copy2(DRIVE_CKPT / "last.keras", LAST_CKPT)
    print("Drive se last.keras restore hua")
if not STATE_PATH.exists() and (DRIVE_CKPT / "train_state.json").exists():
    shutil.copy2(DRIVE_CKPT / "train_state.json", STATE_PATH)

INITIAL_EPOCH = 0
if LAST_CKPT.exists() and STATE_PATH.exists():
    try:
        MODEL = tf.keras.models.load_model(str(LAST_CKPT), compile=False)
        MODEL.compile(
            optimizer=tf.keras.optimizers.Adam(LEARNING_RATE, clipnorm=1.0),
            loss=tf.keras.losses.BinaryCrossentropy(),
            metrics=[tf.keras.metrics.BinaryAccuracy(name="acc"),
                     tf.keras.metrics.AUC(name="auc"),
                     tf.keras.metrics.Precision(name="precision"),
                     tf.keras.metrics.Recall(name="recall")],
        )
        INITIAL_EPOCH = int(json.loads(STATE_PATH.read_text())["epoch"])
        print(f"RESUME: epoch {INITIAL_EPOCH}/{EPOCHS} se continue")
    except Exception as e:
        print("Checkpoint load fail, fresh start:", str(e)[:200])
        INITIAL_EPOCH = 0

if INITIAL_EPOCH >= EPOCHS:
    print("Training already complete (epochs khatam). Cell 11 chalao.")
else:
    print("Fresh/continue training ready.")

# %% [markdown]
# ## Cell 11 — Training (disconnect ho to dobara chalao, khud resume ho jayega)

# %%
# ============================================================
# CELL 11 — Train
# ============================================================
CSV_LOG = LOCAL_RUN / "training_history.csv"

callbacks = [
    PctCheckpoint(SAVE_EVERY, STATE_PATH, LAST_CKPT, DRIVE_CKPT),
    tf.keras.callbacks.CSVLogger(str(CSV_LOG), append=CSV_LOG.exists()),
    tf.keras.callbacks.TerminateOnNaN(),
]

if INITIAL_EPOCH < EPOCHS:
    HISTORY = MODEL.fit(
        TRAIN_DS,
        epochs=EPOCHS,
        initial_epoch=INITIAL_EPOCH,
        steps_per_epoch=STEPS_PER_EPOCH,
        validation_data=VAL_DS,
        validation_steps=VAL_STEPS,
        callbacks=callbacks,
        verbose=1,
    )
else:
    print("Kuch train karne ko nahi bacha.")

# %% [markdown]
# ## Cell 12 — Evaluate + export + download

# %%
# ============================================================
# CELL 12 — Evaluate, export, download
# ============================================================
import numpy as np
import matplotlib.pyplot as plt
from sklearn.metrics import (roc_auc_score, classification_report,
                             confusion_matrix, roc_curve, f1_score)

OUT = LOCAL_RUN / "model_out"
OUT.mkdir(parents=True, exist_ok=True)

# best checkpoint ko final maano
if BEST_CKPT.exists():
    MODEL = tf.keras.models.load_model(str(BEST_CKPT), compile=False)
    print("Best checkpoint load hua")
elif LAST_CKPT.exists():
    MODEL = tf.keras.models.load_model(str(LAST_CKPT), compile=False)
    print("Last checkpoint load hua")

def predict_ds(ds, steps):
    y_true, y_prob = [], []
    for xb, yb in ds.take(steps):
        p = MODEL.predict(xb, verbose=0).ravel()
        y_prob.append(p)
        y_true.append(np.asarray(yb).ravel())
    y_true = np.concatenate(y_true)
    y_prob = np.concatenate(y_prob)
    return y_true, y_prob

y_val, p_val = predict_ds(VAL_DS, VAL_STEPS)
auc = roc_auc_score(y_val, p_val)

# best threshold by F1
thrs = np.linspace(0.05, 0.95, 91)
f1s = [f1_score(y_val, (p_val >= t).astype(int), zero_division=0) for t in thrs]
BEST_THR = float(thrs[int(np.argmax(f1s))])
pred = (p_val >= BEST_THR).astype(int)

print(f"VAL ROC-AUC: {auc:.4f}   best F1: {max(f1s):.4f} @ thr={BEST_THR:.2f}")
print(classification_report(y_val, pred, target_names=["no_burn", "burn"], zero_division=0))

# confusion matrix + ROC plot
cm = confusion_matrix(y_val, pred)
fig, ax = plt.subplots(1, 2, figsize=(11, 4))
ax[0].imshow(cm, cmap="Blues")
for (i, j), v in np.ndenumerate(cm):
    ax[0].text(j, i, str(v), ha="center", va="center")
ax[0].set_xticks([0, 1]); ax[0].set_xticklabels(["no_burn", "burn"])
ax[0].set_yticks([0, 1]); ax[0].set_yticklabels(["no_burn", "burn"])
ax[0].set_title("Confusion matrix")
fpr, tpr, _ = roc_curve(y_val, p_val)
ax[1].plot(fpr, tpr, label=f"AUC={auc:.3f}")
ax[1].plot([0, 1], [0, 1], "--", color="gray")
ax[1].set_title("ROC curve"); ax[1].legend()
plt.tight_layout()
plt.savefig(OUT / "confusion_matrix.png", dpi=130)
plt.close()

# ---- artifacts ----
MODEL.save(OUT / "wildfire_cnn.keras")

meta = {
    "name": "wildfire_burn_change_cnn",
    "framework": "tensorflow",
    "tf_version": tf.__version__,
    "architecture": "Siamese MobileNetV2 (shared backbone) + squared-difference head",
    "task": "before/after burn change detection",
    "input": {"size": [IMG_SIZE, IMG_SIZE], "inputs": ["before", "after"],
              "preprocessing": "mobilenet_v2.preprocess_input (uint8 RGB, [0,255] -> [-1,1])"},
    "output": {"name": "burn_prob", "type": "sigmoid probability 0..1"},
    "labels": {"0": "no_burn", "1": "burn"},
    "threshold": BEST_THR,
    "metrics": {"roc_auc": float(auc), "best_f1": float(max(f1s)),
                "val_samples": int(len(y_val))},
    "data": {"train_pairs": N_TRAIN, "val_pairs": N_VAL,
             "source": "Sentinel-2 RGB 256x256 before/after pairs (FIRMS wildfire events, Pakistan 2020)"},
    "training": {"epochs": EPOCHS, "global_batch": GLOBAL_BATCH,
                 "img_size": IMG_SIZE, "checkpoint_percent": CKPT_PERCENT},
}
(OUT / "model_metadata.json").write_text(json.dumps(meta, indent=2))
(OUT / "labels.json").write_text(json.dumps({"0": "no_burn", "1": "burn"}, indent=2))
(OUT / "eval_metrics.json").write_text(json.dumps(meta["metrics"], indent=2))

# ---- TFLite (backend integration ke liye) ----
try:
    conv = tf.lite.TFLiteConverter.from_keras_model(MODEL)
    conv.optimizations = [tf.lite.Optimize.DEFAULT]
    tfl = conv.convert()
    (OUT / "wildfire_cnn.tflite").write_bytes(tfl)

    it = tf.lite.Interpreter(model_content=tfl)
    det = it.get_input_details()
    meta["tflite"] = {
        "file": "wildfire_cnn.tflite",
        "input_order": [d["name"] for d in det],
        "input_shape": [list(map(int, d["shape"])) for d in det],
        "input_dtype": str(det[0]["dtype"]),
        "note": "input_order follow karo; 'before' pehle, 'after' doosra",
    }

    # Keras vs TFLite parity (ek sample)
    xb0, _ = next(iter(VAL_DS))
    kp = float(MODEL.predict(xb0, verbose=0).ravel()[0])
    it.allocate_tensors()
    for d in it.get_input_details():
        key = "before" if "before" in d["name"] else "after"
        it.set_tensor(d["index"], np.asarray(xb0[key][:1], dtype=d["dtype"]))
    it.invoke()
    tp = float(it.get_tensor(it.get_output_details()[0]["index"]).ravel()[0])
    meta["tflite"]["parity_check"] = {"keras": kp, "tflite": tp, "abs_diff": abs(kp - tp)}
    print(f"TFLite saved: {len(tfl)/1e6:.2f} MB | keras={kp:.4f} tflite={tp:.4f}")

    (OUT / "model_metadata.json").write_text(json.dumps(meta, indent=2))
except Exception as e:
    print("TFLite export skip:", str(e)[:180])

if CSV_LOG.exists():
    shutil.copy2(CSV_LOG, OUT / "training_history.csv")

# ---- Drive par copy ----
for f in OUT.iterdir():
    if f.is_file():
        shutil.copy2(f, DRIVE_OUT / f.name)

# ---- ek zip banao (download ke liye) ----
zip_base = "/content/wildfire_model_export"
shutil.make_archive(zip_base, "zip", OUT)
zip_path = zip_base + ".zip"
shutil.copy2(zip_path, DRIVE_OUT / "wildfire_model_export.zip")
print("ZIP:", zip_path, f"({os.path.getsize(zip_path)/1e6:.1f} MB)")

if IS_COLAB:
    from google.colab import files
    files.download(zip_path)
else:
    print("Local mode: download skip")
print("Artefacts folder:", OUT)

# %% [markdown]
# ## Cell 13 — Reusable inference helper (backend mein copy karne ke liye)
#
# ```python
# prob, label = predict_burn("before.png", "after.png")
# ```

# %%
# ============================================================
# CELL 13 — Inference helper
# ============================================================
def load_pair(path_before, path_after, size=IMG_SIZE):
    def _one(p):
        with Image.open(p) as im:
            im = im.convert("RGB").resize((size, size), Image.BILINEAR)
            return np.asarray(im, dtype=np.float32)
    b = tf.keras.applications.mobilenet_v2.preprocess_input(_one(path_before))
    a = tf.keras.applications.mobilenet_v2.preprocess_input(_one(path_after))
    return {"before": b[None, ...], "after": a[None, ...]}

def predict_burn(path_before, path_after, model=None, threshold=None):
    m = model or MODEL
    t = BEST_THR if threshold is None else threshold
    p = float(m.predict(load_pair(path_before, path_after), verbose=0).ravel()[0])
    return p, ("burn" if p >= t else "no_burn")

if IS_COLAB and N_VAL > 0:
    sample = PLAN["val"][0]
    print(predict_burn(sample["before"], sample["after"]))
