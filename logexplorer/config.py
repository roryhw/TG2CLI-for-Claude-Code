from pathlib import Path

# Absolute path to the logexplorer directory
BASE_DIR = Path(__file__).resolve().parent

# TG2CLI data files — read-only
DB_PATH = BASE_DIR.parent / "data" / "sessions.db"
LOG_PATH = BASE_DIR.parent / "data" / "tg2cli.log"
# Rotated log files: tg2cli.log.1 … tg2cli.log.5
LOG_ROTATION_COUNT = 5

# Server binding
HOST = "0.0.0.0"
PORT = 8082

# SQLite read-only URI
DB_URI = f"file:{DB_PATH}?mode=ro&uri=true"
