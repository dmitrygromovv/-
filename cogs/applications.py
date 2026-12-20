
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


def _get_lock(user_id):
    if user_id not in _submit_locks:
        _submit_locks[user_id] = asyncio.Lock()

    return _submit_locks[user_id]


def _clean(value):
    return str(value or "").strip()


def _get_pending_applications():
    if not isinstance(_app_data, dict):
        return {}

    pending = _app_data.setdefault("pending_applications", {})

    if not isinstance(pending, dict):
        pending = {}
        _app_data["pending_applications"] = pending

    return pending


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

    for field_name in (
        "Удостоверение (ссылка)",
    ):
        if field_name in fields:
            if not _valid_url(fields[field_name]):
                return (
                    False,
                    f"В поле «{field_name}» укажи корректную HTTPS-ссылку.",
                )

    for field_name, value in fields.items():
        if len(_clean(value)) > 300:
            return (
                False,
                f"Поле «{field_name}» слишком длинное.",
            )

    if "Организация (сокращенно)" in fields:
        org = _clean(fields["Организация (сокращенно)"])

        if len(org) < 2:
            return (
                False,
                "Укажи название организации.",
            )

    return True, None


async def _safe_post_panel(channel):
    try:
        await _post_panel(
            channel,
            "roles",
            _panel_embed,
            _panel_view(),
        )
    except Exception:
        logger.exception(
            "Не удалось обновить панель заявок в канале %s",
            getattr(channel, "id", "unknown"),
        )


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

        if not isinstance(_app_data, dict) or not callable(_save_data):
            await interaction.response.send_message(
                "Система заявок временно недоступна. Обратись к администрации.",
                ephemeral=True,
            )
            return

        user = interaction.user

        valid, error = _validate_fields(fields)

        if not valid:
            await interaction.response.send_message(
                error,
                ephemeral=True,
            )
            return

        lock = _get_lock(user.id)

        async with lock:
            # Проверка чёрного списка, если функция передана из main.py.
            if callable(_is_blacklisted):
                try:
                    if _is_blacklisted(user.id):
                        await interaction.response.send_message(
                            "Ты не можешь подавать заявки, "
                            "пока находишься в чёрном списке.",
                            ephemeral=True,
                        )
                        return
                except Exception:
                    logger.exception(
                        "Ошибка проверки чёрного списка пользователя %s",
                        user.id,
                    )
                    await interaction.response.send_message(
                        "Не удалось проверить возможность подачи заявки. "
                        "Попробуй позже.",
                        ephemeral=True,
                    )
                    return

            # Проверка уже существующей ожидающей заявки.
            pending = _get_pending_applications()
            pending_entry = pending.get(str(user.id))

            if pending_entry:
                await interaction.response.send_message(
                    "У тебя уже есть заявка на рассмотрении. "
                    "Дождись решения администрации.",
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

            emb = discord.Embed(
                title=f"Заявка: {self.app_type}",
                description=f"Заявитель: {user.mention}",
                color=discord.Color.orange(),
                timestamp=datetime.now(timezone.utc),
            )

            for field_name, value in fields.items():
                value = _clean(value) or "—"

                emb.add_field(
                    name=field_name[:256],
                    value=value[:1024],
                    inline=False,
                )

            emb.set_footer(
                text=(
                    f"ID заявителя: {user.id} "
                    f"• Тип: {self.app_type}"
                )
            )

            await interaction.response.defer(ephemeral=True)

            try:
                request_message = await interaction.channel.send(
                    embed=emb,
                    view=_approve_view(),
                    allowed_mentions=discord.AllowedMentions.none(),
                )

            except discord.Forbidden:
                await interaction.followup.send(
                    "Бот не может отправить заявку в этот канал. "
                    "Проверь права на отправку сообщений и встраивание ссылок.",
                    ephemeral=True,
                )
                return

            except discord.HTTPException:
                logger.exception(
                    "Discord не принял заявку пользователя %s",
                    user.id,
                )
                await interaction.followup.send(
                    "Не удалось отправить заявку. Попробуй позже.",
                    ephemeral=True,
                )
                return

            # Сохраняем ID сообщения, чтобы не допускать повторную подачу.
            pending[str(user.id)] = {
                "message_id": request_message.id,
                "type": self.app_type,
                "created_at": datetime.now(timezone.utc).isoformat(),
            }

            try:
                _save_data(_app_data)
            except Exception:
                logger.exception(
                    "Не удалось сохранить ожидающую заявку пользователя %s",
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
