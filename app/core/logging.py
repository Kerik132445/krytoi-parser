import logging
from logging.handlers import RotatingFileHandler

from app.core.config import LOG_DIR


def setup_logging(level: int = logging.INFO) -> logging.Logger:
    """Configure application-wide console and rotating file logging."""
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log_file = LOG_DIR / "app.log"

    root = logging.getLogger("leadgen")
    if root.handlers:
        return root

    root.setLevel(level)
    formatter = logging.Formatter(
        fmt="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    console = logging.StreamHandler()
    console.setFormatter(formatter)
    root.addHandler(console)

    file_handler = RotatingFileHandler(
        log_file,
        maxBytes=2 * 1024 * 1024,
        backupCount=3,
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)
    root.addHandler(file_handler)

    return root


def get_logger(name: str) -> logging.Logger:
    setup_logging()
    return logging.getLogger(f"leadgen.{name}")
