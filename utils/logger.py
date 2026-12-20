
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path


LOGGER_NAME = "rmrp_bot"

LOG_MAX_BYTES = 5 * 1024 * 1024
LOG_BACKUP_COUNT = 5


def setup_logger():
    log_dir = Path(__file__).resolve().parent.parent / "logs"

    try:
        log_dir.mkdir(
            parents=True,
            exist_ok=True,
        )
    except OSError as error:
        raise RuntimeError(
            f"Не удалось создать папку логов: {log_dir}"
        ) from error

    logger = logging.getLogger(LOGGER_NAME)
    logger.setLevel(logging.INFO)
    logger.propagate = False

    # Не добавляем обработчики повторно при повторной инициализации.
    if logger.handlers:
        return logger

    formatter = logging.Formatter(
        "%(asctime)s | %(levelname)s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    try:
        file_handler = RotatingFileHandler(
            log_dir / "bot.log",
            maxBytes=LOG_MAX_BYTES,
            backupCount=LOG_BACKUP_COUNT,
            encoding="utf-8",
            delay=True,
        )

        file_handler.setLevel(logging.INFO)
        file_handler.setFormatter(formatter)

    except OSError as error:
        raise RuntimeError(
            f"Не удалось настроить файл логов: {log_dir / 'bot.log'}"
        ) from error

    console_handler = logging.StreamHandler()
    console_handler.setLevel(logging.INFO)
    console_handler.setFormatter(formatter)

    logger.addHandler(file_handler)
    logger.addHandler(console_handler)

    logger.info("Система логирования инициализирована.")

    return logger
