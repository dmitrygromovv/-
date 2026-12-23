# -*- coding: utf-8 -*-

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
from datetime import datetime, timezone


LOGGER_NAME = "rmrp_bot"

LOG_MAX_BYTES = 10 * 1024 * 1024
LOG_BACKUP_COUNT = 10


class UTCFormatter(logging.Formatter):
    """Форматтер с временными метками UTC."""

    converter = staticmethod(
        lambda timestamp: datetime.fromtimestamp(
            timestamp,
            tz=timezone.utc,
        ).timetuple()
    )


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

    # Не создаём повторные обработчики при повторном запуске настройки.
    if logger.handlers:
        return logger

    formatter = UTCFormatter(
        "%(asctime)s UTC | %(levelname)s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    file_handler = None
    console_handler = None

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

        console_handler = logging.StreamHandler()
        console_handler.setLevel(logging.INFO)
        console_handler.setFormatter(formatter)

        logger.addHandler(file_handler)
        logger.addHandler(console_handler)

        logger.info("Система логирования инициализирована.")

        return logger

    except OSError as error:
        if file_handler is not None:
            file_handler.close()

        if console_handler is not None:
            console_handler.close()

        logger.handlers.clear()

        raise RuntimeError(
            f"Не удалось настроить файл логов: {log_dir / 'bot.log'}"
        ) from error