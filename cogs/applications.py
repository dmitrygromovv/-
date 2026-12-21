
import asyncio
import logging
import re
import time
from datetime import datetime, timezone
from urllib.parse import urlparse

import discord
from discord import ui

from cogs.base import BaseModal


logger = logging.getLogger("rmrp_bot")

_app_data = None
_save_data = None
_approve_view = None
_post_panel = None
_panel_embed = None
_panel_view = None
_is_blacklisted = None

_submit_locks = {}
_last_submission = {}

SUBMISSION_COOLDOWN = 60
SENDING_RESERVATION_TTL = 900


def configure_applications(
    data,
    save_data,
    approve_view,
    post_panel,
    panel_embed,
    panel_view,
    is_blacklisted=None,
):
    global _app_data, _save_data, _approve_view
    global _post_panel, _panel_embed, _panel_view
    global _is_blacklisted

    _app_data = data
    _save_data = save_data
    _approve_view = approve_view
    _post_panel = post_panel
    _panel_embed = panel_embed
    _panel_view = panel_view
    _is_blacklisted = is_blacklisted


def _clean(value):
    return str(value or "").strip()


def _get_pending_applications():
    if not isinstance(_app_data, dict):
        raise RuntimeError("Хранилище заявок не настроено.")

    pending = _app_data.setdefault("pending_applications", {})

    if not isinstance(pending, dict):
        raise RuntimeError("Некорректный раздел pending_applications.")

    return pending


def _save():
    if not callable(_save_data):
        raise RuntimeError("Функция сохранения данных не настроена.")

    _save_data(_app_data)


def _check_blacklist(user_id):
    if not callable(_is_blacklisted):
        logger.error("Проверка ЧС не подключена к applications.py.")
        return True

    try:
        return bool(_is_blacklisted(user_id))
    except Exception:
        logger.exception(
            "Ошибка проверки ЧС пользователя %s.",
            user_id,
        )
        return True


def _get_lock(user_id):
    user_id = int(user_id)

    if user_id not in _submit_locks:
        _submit_locks[user_id] = asyncio.Lock()

    return _submit_locks[user_id]


def _cleanup_locks():
    for user_id, lock in list(_submit_locks.items()):
        if not lock.locked():
            _submit_locks.pop(user_id, None)


def _valid_name(value):
    value = _clean(value)

    if not 3 <= len(value) <= 64:
        return False

    return bool(re.fullmatch(r"[А-Яа-яЁёA-Za-z -]+", value))


def _valid_static(value):
    value = _clean(value)
    return bool(re.fullmatch(r"\d{1,32}", value))


def _valid_url(value):
    value = _clean(value)

    if not value or len(value) > 200:
        return False

    try:
        parsed = urlparse(value)

        return (
            parsed.scheme.lower() == "https"
            and bool(parsed.hostname)
            and "." in parsed.hostname
            and parsed.username is None
            and parsed.password is None
            and parsed.port in (None, 443)
        )
    except ValueError:
        return False


def _validate_fields(fields):
    name = _clean(fields.get("Имя Фамилия"))
    static = _clean(fields.get("Номер паспорта (статик)"))

    if not _valid_name(name):
        return (
            False,
            "Укажи корректные имя и фамилию. "
            "Допускаются русские или английские буквы, пробел и дефис.",
        )

    if not _valid_static(static):
        return (
            False,
            "Статик должен содержать только цифры "
            "и иметь длину от 1 до 32 символов.",
        )

    if "Удостоверение (ссылка)" in fields:
        if not _valid_url(fields["Удостоверение (ссылка)"]):
            return (
                False,
                "В поле «Удостоверение (ссылка)» "
                "укажи корректную HTTPS-ссылку.",
            )

    for field_name, value in fields.items():
        if len(_clean(value)) > 300:
            return False, f"Поле «{field_name}» слишком длинное."

    if "Организация (сокращенно)" in fields:
        org = _clean(fields["Организация (сокращенно)"])

        if len(org) < 2:
            return False, "Укажи название организации."

    return True, None


def _make_embed(user, app_type, fields):
    embed = discord.Embed(
        title=f"Заявка: {app_type}",
        description=f"Заявитель: {user.mention}",
        color=discord.Color.orange(),
        timestamp=datetime.now(timezone.utc),
    )

    for field_name, value in fields.items():
        value = _clean(value) or "—"

        embed.add_field(
            name=field_name[:256],
            value=value[:1024],
            inline=False,
        )

    embed.set_footer(
        text=f"ID заявителя: {user.id} • Тип: {app_type}"
    )

    return embed


async def _safe_post_panel(channel):
    if not callable(_post_panel) or not callable(_panel_view):
        logger.error("Функции публикации панели заявок не настроены.")
        return

    try:
        await _post_panel(
            channel,
            "roles",
            _panel_embed,
            _panel_view(),
        )
    except Exception:
        logger.exception(
            "Не удалось обновить панель заявок в канале %s.",
            getattr(channel, "id", "unknown"),
        )


def _remove_reservation(user_id):
    pending = _get_pending_applications()
    pending.pop(str(user_id), None)

    try:
        _save()
    except Exception:
        logger.exception(
            "Не удалось удалить резерв заявки пользователя %s.",
            user_id,
        )


def _has_pending_application(user_id):
    pending = _get_pending_applications()
    key = str(user_id)
    entry = pending.get(key)

    if not isinstance(entry, dict):
        return False

    # Незавершённый резерв после аварийного прерывания
    # удаляется через установленное время.
    if entry.get("status") == "sending":
        created_at = entry.get("created_at")

        try:
            created = datetime.fromisoformat(created_at)
            if created.tzinfo is None:
                created = created.replace(tzinfo=timezone.utc)

            age = (
                datetime.now(timezone.utc) - created
            ).total_seconds()

            if age > SENDING_RESERVATION_TTL:
                pending.pop(key, None)
                _save()
                return False
        except (TypeError, ValueError):
            logger.warning(
                "Некорректная дата резерва заявки пользователя %s.",
                user_id,
            )

    return True


class ApplicantModal(BaseModal):
    app_type = "?"

    async def submit_app(
        self,
        interaction: discord.Interaction,
        fields: dict,
    ):
        if interaction.guild is None or interaction.channel is None:
            await interaction.response.send_message(
                "Заявки можно отправлять только на сервере.",
                ephemeral=True,
            )
            return

        if (
            not isinstance(_app_data, dict)
            or not callable(_save_data)
            or not callable(_approve_view)
        ):
            await interaction.response.send_message(
                "Система заявок временно недоступна. "
                "Обратись к администрации.",
                ephemeral=True,
            )
            return

        user = interaction.user

        # Проверяем ЧС до обработки заявки.
        if _check_blacklist(user.id):
            await interaction.response.send_message(
                "Ты находишься в чёрном списке "
                "и не можешь подавать заявки.",
                ephemeral=True,
            )
            return

        valid, error = _validate_fields(fields)

        if not valid:
            await interaction.response.send_message(
                error,
                ephemeral=True,
            )
            return

        lock = _get_lock(user.id)

        async with lock:
            # Повторная проверка ЧС непосредственно перед отправкой.
            if _check_blacklist(user.id):
                await interaction.response.send_message(
                    "Ты не можешь подавать заявки, "
                    "пока находишься в чёрном списке.",
                    ephemeral=True,
                )
                return

            try:
                if _has_pending_application(user.id):
                    await interaction.response.send_message(
                        "У тебя уже есть заявка на рассмотрении. "
                        "Дождись решения администрации.",
                        ephemeral=True,
                    )
                    return
            except Exception:
                logger.exception(
                    "Ошибка проверки ожидающих заявок пользователя %s.",
                    user.id,
                )
                await interaction.response.send_message(
                    "Не удалось проверить предыдущие заявки. "
                    "Попробуй позже.",
                    ephemeral=True,
                )
                return

            now = time.monotonic()
            last = _last_submission.get(user.id, 0.0)

            remaining = SUBMISSION_COOLDOWN - (now - last)

            if remaining > 0:
                await interaction.response.send_message(
                    f"Подожди {int(remaining) + 1} сек. "
                    "перед следующей заявкой.",
                    ephemeral=True,
                )
                return

            # Сначала сохраняем резерв. Это защищает от двойной
            # отправки при одновременных нажатиях и сбоях.
            pending = _get_pending_applications()
            pending[str(user.id)] = {
                "message_id": None,
                "type": self.app_type,
                "status": "sending",
                "created_at": datetime.now(timezone.utc).isoformat(),
            }

            try:
                _save()
            except Exception:
                pending.pop(str(user.id), None)

                logger.exception(
                    "Не удалось создать резерв заявки пользователя %s.",
                    user.id,
                )

                await interaction.response.send_message(
                    "Не удалось сохранить заявку. "
                    "Попробуй позже.",
                    ephemeral=True,
                )
                return

            embed = _make_embed(user, self.app_type, fields)

            await interaction.response.defer(ephemeral=True)

            try:
                request_message = await interaction.channel.send(
                    embed=embed,
                    view=_approve_view(),
                    allowed_mentions=discord.AllowedMentions.none(),
                )

            except discord.Forbidden:
                _remove_reservation(user.id)

                await interaction.followup.send(
                    "Бот не может отправить заявку в этот канал. "
                    "Проверь права на отправку сообщений "
                    "и встраивание ссылок.",
                    ephemeral=True,
                )
                return

            except discord.HTTPException:
                _remove_reservation(user.id)

                logger.exception(
                    "Discord не принял заявку пользователя %s.",
                    user.id,
                )

                await interaction.followup.send(
                    "Не удалось отправить заявку. Попробуй позже.",
                    ephemeral=True,
                )
                return

            except Exception:
                _remove_reservation(user.id)

                logger.exception(
                    "Неожиданная ошибка отправки заявки пользователя %s.",
                    user.id,
                )

                await interaction.followup.send(
                    "Произошла ошибка при отправке заявки. "
                    "Попробуй позже.",
                    ephemeral=True,
                )
                return

            # Обновляем резерв ID отправленного сообщения.
            pending[str(user.id)] = {
                "message_id": str(request_message.id),
                "type": self.app_type,
                "status": "pending",
                "created_at": datetime.now(timezone.utc).isoformat(),
            }

            try:
                _save()
            except Exception:
                logger.exception(
                    "Не удалось сохранить ID заявки пользователя %s.",
                    user.id,
                )

            _last_submission[user.id] = now

            await interaction.followup.send(
                "Заявка отправлена на рассмотрение!",
                ephemeral=True,
            )

            asyncio.create_task(
                _safe_post_panel(interaction.channel)
            )

        _cleanup_locks()


class VSRFModal(ApplicantModal):
    app_type = "ВС РФ"

    def __init__(self):
        super().__init__(title="Заявка — ВС РФ")

        self.add_item(
            ui.TextInput(
                label="Имя Фамилия",
                placeholder="Иван Иванов",
                max_length=64,
                required=True,
            )
        )

        self.add_item(
            ui.TextInput(
                label="Номер паспорта (статик)",
                max_length=32,
                required=True,
            )
        )

        self.add_item(
            ui.TextInput(
                label="Призыв/Электронная заявка",
                max_length=32,
                placeholder="призыв или электронная заявка",
                required=True,
            )
        )

    def prefill(self, saved):
        self.children[0].default = saved.get("name") or None
        self.children[1].default = saved.get("static") or None

    async def on_submit(self, interaction):
        await self.submit_app(
            interaction,
            {
                "Имя Фамилия": self.children[0].value,
                "Номер паспорта (статик)": self.children[1].value,
                "Призыв/Электронная заявка": self.children[2].value,
            },
        )


class UKMBModal(ApplicantModal):
    app_type = "УКМБ"

    def __init__(self):
        super().__init__(title="Заявка — УКМБ")

        self.add_item(
            ui.TextInput(
                label="Имя Фамилия",
                placeholder="Иван Иванов",
                max_length=64,
                required=True,
            )
        )

        self.add_item(
            ui.TextInput(
                label="Номер паспорта (статик)",
                max_length=32,
                required=True,
            )
        )

    def prefill(self, saved):
        self.children[0].default = saved.get("name") or None
        self.children[1].default = saved.get("static") or None

    async def on_submit(self, interaction):
        await self.submit_app(
            interaction,
            {
                "Имя Фамилия": self.children[0].value,
                "Номер паспорта (статик)": self.children[1].value,
            },
        )


class SupplyModal(ApplicantModal):
    app_type = "ДОСТУП К ПОСТАВКАМ"

    def __init__(self):
        super().__init__(title="Заявка — Доступ к поставкам")

        self.add_item(
            ui.TextInput(
                label="Имя Фамилия",
                placeholder="Иван Иванов",
                max_length=64,
                required=True,
            )
        )

        self.add_item(
            ui.TextInput(
                label="Номер паспорта (статик)",
                max_length=32,
                required=True,
            )
        )

        self.add_item(
            ui.TextInput(
                label="Организация (сокращенно)",
                max_length=64,
                required=True,
            )
        )

        self.add_item(
            ui.TextInput(
                label="Удостоверение (ссылка)",
                max_length=200,
                required=True,
            )
        )

    def prefill(self, saved):
        self.children[0].default = saved.get("name") or None
        self.children[1].default = saved.get("static") or None

    async def on_submit(self, interaction):
        await self.submit_app(
            interaction,
            {
                "Имя Фамилия": self.children[0].value,
                "Номер паспорта (статик)": self.children[1].value,
                "Организация (сокращенно)": self.children[2].value,
                "Удостоверение (ссылка)": self.children[3].value,
            },
        )


class GovModal(ApplicantModal):
    app_type = "ГОС СОТРУДНИК"

    def __init__(self):
        super().__init__(title="Заявка — Гос. сотрудник")

        self.add_item(
            ui.TextInput(
                label="Имя Фамилия",
                placeholder="Иван Иванов",
                max_length=64,
                required=True,
            )
        )

        self.add_item(
            ui.TextInput(
                label="Номер паспорта (статик)",
                max_length=32,
                required=True,
            )
        )

        self.add_item(
            ui.TextInput(
                label="Цель",
                style=discord.TextStyle.paragraph,
                max_length=300,
                required=True,
            )
        )

        self.add_item(
            ui.TextInput(
                label="Организация (сокращенно)",
                max_length=64,
                required=True,
            )
        )

        self.add_item(
            ui.TextInput(
                label="Удостоверение (ссылка)",
                max_length=200,
                required=True,
            )
        )

    def prefill(self, saved):
        self.children[0].default = saved.get("name") or None
        self.children[1].default = saved.get("static") or None

    async def on_submit(self, interaction):
        await self.submit_app(
            interaction,
            {
                "Имя Фамилия": self.children[0].value,
                "Номер паспорта (статик)": self.children[1].value,
                "Цель": self.children[2].value,
                "Организация (сокращенно)": self.children[3].value,
                "Удостоверение (ссылка)": self.children[4].value,
            },
        )
