
import json
import logging
import os
import shutil
import tempfile
import threading
from datetime import datetime


DATA_FILE = None
logger = None

_storage_lock = threading.RLock()

# Сколько обычных резервных копий хранить.
BACKUP_LIMIT = 30


def configure_storage(data_file, log):
    global DATA_FILE, logger

    if not data_file:
        raise ValueError("Не указан путь к файлу данных.")

    DATA_FILE = os.path.abspath(data_file)
    logger = log or logging.getLogger("rmrp_bot")

    directory = os.path.dirname(DATA_FILE)
    os.makedirs(directory, exist_ok=True)


def _check_config():
    if DATA_FILE is None:
        raise RuntimeError(
            "Хранилище не настроено. "
            "Сначала вызови configure_storage()."
        )


def _backup_directory():
    return os.path.join(
        os.path.dirname(DATA_FILE),
        "backups",
    )


def _create_backup(source_file, prefix="data_backup"):
    if not os.path.isfile(source_file):
        return None

    backup_dir = _backup_directory()
    os.makedirs(backup_dir, exist_ok=True)

    timestamp = datetime.now().strftime(
        "%Y%m%d_%H%M%S_%f"
    )

    backup_file = os.path.join(
        backup_dir,
        f"{prefix}_{timestamp}.json",
    )

    temp_path = None

    try:
        file_descriptor, temp_path = tempfile.mkstemp(
            prefix=".backup_",
            suffix=".tmp",
            dir=backup_dir,
        )
        os.close(file_descriptor)

        shutil.copy2(source_file, temp_path)
        os.replace(temp_path, backup_file)
        temp_path = None

        return backup_file

    finally:
        if temp_path and os.path.exists(temp_path):
            try:
                os.remove(temp_path)
            except OSError:
                if logger:
                    logger.warning(
                        "Не удалось удалить временную копию: %s",
                        temp_path,
                    )


def _prune_backups():
    """
    Удаляет старые обычные резервные копии.
    Копии повреждённых файлов data_corrupted_* не удаляются.
    """
    backup_dir = _backup_directory()

    if not os.path.isdir(backup_dir):
        return

    try:
        backups = []

        for filename in os.listdir(backup_dir):
            if not (
                filename.startswith("data_backup_")
                and filename.endswith(".json")
            ):
                continue

            path = os.path.join(backup_dir, filename)

            if os.path.isfile(path):
                backups.append(path)

        backups.sort(
            key=os.path.getmtime,
            reverse=True,
        )

        for old_backup in backups[BACKUP_LIMIT:]:
            try:
                os.remove(old_backup)
            except OSError:
                if logger:
                    logger.warning(
                        "Не удалось удалить старую резервную копию: %s",
                        old_backup,
                    )

    except OSError:
        if logger:
            logger.exception(
                "Не удалось выполнить очистку резервных копий."
            )


def load_data():
    _check_config()

    with _storage_lock:
        if not os.path.exists(DATA_FILE):
            return {}

        try:
            with open(
                DATA_FILE,
                "r",
                encoding="utf-8",
            ) as file:
                loaded = json.load(file)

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
            try:
                backup_file = _create_backup(
                    DATA_FILE,
                    prefix="data_corrupted",
                )
            except OSError as backup_error:
                if logger:
                    logger.exception(
                        "Не удалось создать копию повреждённого data.json."
                    )

                raise RuntimeError(
                    "Файл data.json повреждён, "
                    "и резервную копию создать не удалось: "
                    f"{backup_error}"
                ) from error

            if logger:
                logger.critical(
                    "data.json повреждён. "
                    "Копия сохранена: %s",
                    backup_file,
                )

            raise RuntimeError(
                "Запуск остановлен, чтобы не потерять данные. "
                f"Повреждённый файл сохранён: {backup_file}"
            ) from error

        except OSError as error:
            if logger:
                logger.exception(
                    "Ошибка чтения файла данных."
                )

            raise RuntimeError(
                f"Не удалось прочитать data.json: {error}"
            ) from error


def save_data(data):
    _check_config()

    if not isinstance(data, dict):
        raise ValueError(
            "Сохраняемые данные должны быть словарём."
        )

    with _storage_lock:
        directory = os.path.dirname(DATA_FILE)
        os.makedirs(directory, exist_ok=True)

        try:
            serialized = json.dumps(
                data,
                ensure_ascii=False,
                indent=2,
                allow_nan=False,
            )
        except (TypeError, ValueError) as error:
            raise ValueError(
                f"Не удалось сериализовать данные: {error}"
            ) from error

        temp_path = None

        try:
            file_descriptor, temp_path = tempfile.mkstemp(
                prefix=".data_",
                suffix=".tmp",
                dir=directory,
            )

            with os.fdopen(
                file_descriptor,
                "w",
                encoding="utf-8",
                newline="\n",
            ) as file:
                file.write(serialized)
                file.flush()
                os.fsync(file.fileno())

            # Резервная копия полезна, но её ошибка не должна
            # блокировать сохранение новых данных.
            if os.path.isfile(DATA_FILE):
                try:
                    backup_file = _create_backup(
                        DATA_FILE,
                        prefix="data_backup",
                    )

                    if backup_file:
                        _prune_backups()

                except OSError:
                    if logger:
                        logger.exception(
                            "Не удалось создать резервную копию. "
                            "Продолжаю сохранение основного файла."
                        )

            # Атомарно заменяем основной файл.
            os.replace(temp_path, DATA_FILE)
            temp_path = None

        except OSError as error:
            if logger:
                logger.exception(
                    "Ошибка сохранения файла данных."
                )

            raise RuntimeError(
                f"Не удалось сохранить data.json: {error}"
            ) from error

        finally:
            if temp_path and os.path.exists(temp_path):
                try:
                    os.remove(temp_path)
                except OSError:
                    if logger:
                        logger.warning(
                            "Не удалось удалить временный файл: %s",
                            temp_path,
                        )
