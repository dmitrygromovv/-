
import os
import json
import shutil
from datetime import datetime


DATA_FILE = None
logger = None


def configure_storage(data_file, log):
    global DATA_FILE, logger

    if not data_file:
        raise ValueError("Не указан путь к файлу данных.")

    DATA_FILE = os.path.abspath(data_file)
    logger = log


def _check_config():
    if DATA_FILE is None:
        raise RuntimeError(
            "Хранилище не настроено. "
            "Сначала вызови configure_storage()."
        )


def load_data():
    _check_config()

    if not os.path.exists(DATA_FILE):
        return {}

    try:
        with open(DATA_FILE, "r", encoding="utf-8") as f:
            loaded = json.load(f)

        if not isinstance(loaded, dict):
            raise ValueError(
                "Корневой объект data.json должен быть словарём."
            )

        return loaded

    except (
        json.JSONDecodeError,
        UnicodeDecodeError,
        ValueError,
    ) as error:
        backup_dir = os.path.join(
            os.path.dirname(DATA_FILE),
            "backups",
        )
        os.makedirs(backup_dir, exist_ok=True)

        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")

        backup_file = os.path.join(
            backup_dir,
            f"data_corrupted_{timestamp}.json",
        )

        try:
            shutil.copy2(DATA_FILE, backup_file)
        except OSError as backup_error:
            raise RuntimeError(
                "Не удалось сохранить резервную копию data.json: "
                f"{backup_error}"
            ) from backup_error

        if logger:
            logger.critical(
                "data.json повреждён. Копия сохранена: %s",
                backup_file,
            )

        raise RuntimeError(
            "Запуск остановлен, чтобы не потерять данные. "
            f"Повреждённый файл сохранён: {backup_file}"
        ) from error


def save_data(d):
    _check_config()

    if not isinstance(d, dict):
        raise ValueError(
            "Сохраняемые данные должны быть словарём."
        )

    directory = os.path.dirname(DATA_FILE)
    os.makedirs(directory, exist_ok=True)

    temp_file = DATA_FILE + ".tmp"

    try:
        with open(temp_file, "w", encoding="utf-8") as f:
            json.dump(
                d,
                f,
                ensure_ascii=False,
                indent=2,
            )
            f.flush()
            os.fsync(f.fileno())

        os.replace(temp_file, DATA_FILE)

    finally:
        try:
            if os.path.exists(temp_file):
                os.remove(temp_file)
        except OSError:
            if logger:
                logger.warning(
                    "Не удалось удалить временный файл: %s",
                    temp_file,
                )
