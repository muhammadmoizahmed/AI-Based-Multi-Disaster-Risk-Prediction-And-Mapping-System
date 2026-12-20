import os
import sys
import tempfile

os.environ.setdefault("EARTHQUAKE_STORE_PREDICTIONS", "false")
os.environ.setdefault("FLOOD_LSTM_STORE_PREDICTIONS", "false")
os.environ.setdefault("WILDFIRE_STORE_PREDICTIONS", "false")
os.environ.setdefault(
    "WILDFIRE_SQLITE_PATH",
    os.path.join(tempfile.gettempdir(), "disasterguard_wildfire_test.db"),
)

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)
