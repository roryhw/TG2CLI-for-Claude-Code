import logging
import logging.handlers
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent / "data"


def setup_logging() -> logging.Logger:
    DATA_DIR.mkdir(exist_ok=True)

    logger = logging.getLogger("tg2cli")
    logger.setLevel(logging.DEBUG)

    fh = logging.handlers.RotatingFileHandler(
        DATA_DIR / "tg2cli.log",
        maxBytes=10 * 1024 * 1024,  # 10 MB
        backupCount=5,
    )
    fh.setLevel(logging.DEBUG)

    ch = logging.StreamHandler()
    ch.setLevel(logging.INFO)

    fmt = logging.Formatter("%(asctime)s %(name)s %(levelname)s %(message)s")
    fh.setFormatter(fmt)
    ch.setFormatter(fmt)

    logger.addHandler(fh)
    logger.addHandler(ch)

    return logger


logger = setup_logging()
