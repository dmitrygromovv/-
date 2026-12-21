
import asyncio
import logging
import time
from datetime import datetime, timezone

import discord
from discord import ui

from cogs.base import BaseView


logger = logging.getLogger("rmrp_bot")

_get_org = None
_post_panel = None
_supply_panel_embed = None
_staff_check = None
_parse_footer = None
_mark_decided = None
_msk = None
_data = None
_save_data = None
_is_blacklisted = None

_decision_locks = {}
_submission_locks = {}

SUPPLY_TYPES = (
    "ОБ-7",
    "РЛС",
    "ВС",
)

SUPPLY_COOLDOWN = 60
PENDING_TIMEOUT = 24 * 60 * 60


def configure_supply(
    get_org,
    post_panel,
    supply_panel_embed,
    staff_check,
    parse_footer,
    mark_decided,
    msk,
    data=None,
    save_data=None,
    is_blacklisted=None,
):
    global _get_org, _post_panel, _supply_panel_embed
    global _staff_check, _parse_footer, _mark_decided, _msk
    global _data, _save_data, _is_blacklisted

    _get_org = get_org
    _post_panel = post_panel
    _supply_panel_embed = supply_panel_embed
    _staff_check = staff_check
    _parse_footer = parse_footer
    _mark_decided = mark_decided
    _msk = msk

    _data = data
    _save_data = save_data
    _is_blacklisted = is_blacklisted


def _storage_ready():
    return isinstance(_data, dict) and callable(_save_data)


def _save():
    if not _storage_ready():
        logger.error(
            "Хранилище поставок не подключено. "
            "Проверь configure_supply в main.py."
        )
        return False

    try:
        _save_data(_data)
        return True
    except Exception:
        logger.exception("Не удалось сохранить данные поставок.")
        return False


def _get_requests():
    if not isinstance(_data, dict):
        return {}

    requests = _data.setdefault("supply_requests", {})

    if not isinstance(requests, dict):
        logger.error("Некорректный формат supply_requests.")
        requests = {}
        _data["supply_requests"] = requests

    return requests


def _get_decisions():
    if not isinstance(_data, dict):
        return {}

    decisions = _data.setdefault("supply_decisions", {})

    if not isinstance(decisions, dict):
        logger.error("Некорректный формат supply_decisions.")
        decisions = {}
        _data["supply_decisions"] = decisions

    return decisions


def _get_lock(lock_dict, key):
    key = int(key)

    lock = lock_dict.get(key)

    if lock is None:
        lock = asyncio.Lock()
        lock_dict[key] = lock

    return lock


def _is_persistently_decided(message_id):
    decisions = _get_decisions()

    return str(message_id) in decisions


def _is_decided(message):
    if _is_persistently_decided(message.id):
        return True

    if not message.embeds:
        return False

    embed = message.embeds[0]
    description = embed.description or ""

    if "Рассмотрел -" in description:
        return True

    if not message.components:
        return True

    return False


def _check_blacklist(user_id):
    if not callable(_is_blacklisted):
        logger.error(
            "Проверка ЧС не подключена к supply.py. "
            "Запрос поставки заблокирован."
        )
        return True

    try:
        return bool(_is_blacklisted(user_id))
    except Exception:
        logger.exception(
            "Ошибка проверки ЧС пользователя %s.",
            user_id,
        )
        return True


def _reserve_request(user_id):
    """
    Резервирует заявку до отправки сообщения.
    Не позволяет отправить несколько активных запросов.
    """
    requests = _get_requests()
    user_key = str(user_id)
    now = time.time()

    record = requests.get(user_key)

    if isinstance(record, dict):
        status = record.get("status")
        created_at = record.get("created_at", 0)

        if status in ("pending", "processing"):
            if now - float(created_at or 0) < PENDING_TIMEOUT:
                return False, "У тебя уже есть необработанный запрос на поставку."

            # Старый запрос завис более суток.
            requests.pop(user_key, None)

        last_submission = float(
            record.get("last_submission", 0) or 0
        )
    else:
        last_submission = 0

    remaining = SUPPLY_COOLDOWN - (now - last_submission)

    if remaining > 0:
        return (
            False,
            f"Повторный запрос можно отправить через {int(remaining) + 1} сек.",
        )

    requests[user_key] = {
        "status": "pending",
        "created_at": now,
        "last_submission": now,
        "message_id": None,
    }

    if not _save():
        requests.pop(user_key, None)
        return False, "Не удалось сохранить запрос. Попробуй позже."

    return True, None


def _release_failed_request(user_id):
    requests = _get_requests()
    user_key = str(user_id)

    requests.pop(user_key, None)
    _save()


def _set_request_message(user_id, message_id):
    requests = _get_requests()
    user_key = str(user_id)

    record = requests.get(user_key)

    if not isinstance(record, dict):
        logger.error(
            "Не найдена резервная запись поставки пользователя %s.",
            user_id,
        )
        return False

    record["message_id"] = int(message_id)

    return _save()


async def _safe_post_panel(channel):
    try:
        await _post_panel(
            channel,
            "supply",
            _supply_panel_embed,
            SupplyPanelView(),
        )
    except Exception:
        logger.exception(
            "Не удалось опубликовать панель поставок в канале %s",
            getattr(channel, "id", "unknown"),
        )


def _quick_select(options, callback):
    class Select(ui.Select):
        def __init__(self):
            super().__init__(
                placeholder="Выбери вариант",
                options=options,
                min_values=1,
                max_values=1,
            )

        async def callback(self, interaction):
            await callback(interaction)

    class SelectView(BaseView):
        def __init__(self):
            super().__init__(timeout=120)
            self.add_item(Select())

    return SelectView()


class SupplyPanelView(BaseView):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label="Запросить поставку",
        style=discord.ButtonStyle.success,
        emoji="📦",
        custom_id="supply_request_btn",
    )
    async def request(self, interaction, _):
        options = [
            discord.SelectOption(
                label=supply_type,
                value=supply_type,
            )
            for supply_type in SUPPLY_TYPES
        ]

        async def on_pick(sel_interaction):
            if (
                sel_interaction.guild is None
                or sel_interaction.channel is None
            ):
                await sel_interaction.response.send_message(
                    "Запрос можно отправить только на сервере.",
                    ephemeral=True,
                )
                return

            values = sel_interaction.data.get("values", [])

            if len(values) != 1 or values[0] not in SUPPLY_TYPES:
                await sel_interaction.response.send_message(
                    "Выбран недопустимый тип поставки.",
                    ephemeral=True,
                )
                return

            user = sel_interaction.user
            supply_type = values[0]

            if _check_blacklist(user.id):
                await sel_interaction.response.send_message(
                    "Пользователи из чёрного списка не могут "
                    "отправлять запросы на поставку.",
                    ephemeral=True,
                )
                return

            try:
                organization = _get_org(user.id)
            except Exception:
                logger.exception(
                    "Ошибка получения организации участника %s",
                    user.id,
                )
                organization = None

            if (
                not organization
                or not str(organization).strip()
                or str(organization).strip() == "—"
            ):
                await sel_interaction.response.send_message(
                    "Не удалось определить твою организацию. "
                    "Обратись в отдел кадров для проверки данных.",
                    ephemeral=True,
                )
                return

            await sel_interaction.response.defer(ephemeral=True)

            async with _get_lock(_submission_locks, user.id):
                # Повторная проверка непосредственно перед отправкой.
                if _check_blacklist(user.id):
                    await sel_interaction.followup.send(
                        "Ты находишься в чёрном списке. "
                        "Запрос отправить нельзя.",
                        ephemeral=True,
                    )
                    return

                if not _storage_ready():
                    await sel_interaction.followup.send(
                        "Хранилище поставок не настроено. "
                        "Обратись к администратору бота.",
                        ephemeral=True,
                    )
                    return

                reserved, error_text = _reserve_request(user.id)

                if not reserved:
                    await sel_interaction.followup.send(
                        error_text,
                        ephemeral=True,
                    )
                    return

                emb = discord.Embed(
                    title="📦 Запрос поставки",
                    description=f"Запрос поставки от {user.mention}",
                    color=discord.Color.green(),
                    timestamp=datetime.now(_msk),
                )

                emb.add_field(
                    name="Запросил",
                    value=user.mention,
                    inline=False,
                )

                emb.add_field(
                    name="Организация",
                    value=str(organization)[:1024],
                    inline=False,
                )

                emb.add_field(
                    name="Тип поставки",
                    value=supply_type,
                    inline=False,
                )

                emb.set_footer(
                    text=f"ID заявителя: {user.id} • Тип: ПОСТАВКА"
                )

                try:
                    message = await sel_interaction.channel.send(
                        embed=emb,
                        view=SupplyDecideView(),
                        allowed_mentions=discord.AllowedMentions.none(),
                    )

                except discord.Forbidden:
                    _release_failed_request(user.id)

                    await sel_interaction.followup.send(
                        "Бот не может опубликовать запрос. "
                        "Проверь права на отправку сообщений и "
                        "встраивание ссылок.",
                        ephemeral=True,
                    )
                    return

                except discord.HTTPException:
                    _release_failed_request(user.id)

                    logger.exception(
                        "Не удалось отправить запрос поставки от %s",
                        user.id,
                    )

                    await sel_interaction.followup.send(
                        "Не удалось отправить запрос. Попробуй позже.",
                        ephemeral=True,
                    )
                    return

                if not _set_request_message(user.id, message.id):
                    logger.critical(
                        "Сообщение поставки %s отправлено, "
                        "но его ID не сохранён.",
                        message.id,
                    )

                await sel_interaction.followup.send(
                    "Запрос на поставку отправлен!",
                    ephemeral=True,
                )

                asyncio.create_task(
                    _safe_post_panel(sel_interaction.channel)
                )

        await interaction.response.send_message(
            "Выбери тип поставки:",
            ephemeral=True,
            view=_quick_select(options, on_pick),
        )


class SupplyDecideView(BaseView):
    def __init__(self):
        super().__init__(timeout=None)

    async def _common(self, interaction):
        if (
            interaction.guild is None
            or interaction.message is None
        ):
            await interaction.response.send_message(
                "Не удалось определить сервер или запрос.",
                ephemeral=True,
            )
            return None

        try:
            allowed = await _staff_check(interaction)
        except Exception:
            logger.exception(
                "Ошибка проверки прав при обработке поставки"
            )

            if not interaction.response.is_done():
                await interaction.response.send_message(
                    "Не удалось проверить права. Попробуй позже.",
                    ephemeral=True,
                )

            return None

        if not allowed:
            if not interaction.response.is_done():
                await interaction.response.send_message(
                    "Недостаточно прав для обработки запроса.",
                    ephemeral=True,
                )
            return None

        try:
            applicant_id, request_type, _ = _parse_footer(
                interaction.message
            )
        except Exception:
            logger.exception(
                "Не удалось разобрать запрос поставки %s",
                interaction.message.id,
            )
            applicant_id = None
            request_type = None

        if applicant_id is None or request_type != "ПОСТАВКА":
            await interaction.response.send_message(
                "Не удалось определить заявителя или тип запроса.",
                ephemeral=True,
            )
            return None

        if applicant_id == interaction.user.id:
            await interaction.response.send_message(
                "Нельзя одобрять или отклонять собственный запрос.",
                ephemeral=True,
            )
            return None

        return applicant_id

    async def _decide(self, interaction, emoji, result_text):
        applicant_id = await self._common(interaction)

        if applicant_id is None:
            return

        message = interaction.message
        message_id = message.id

        async with _get_lock(_decision_locks, message_id):
            if _is_decided(message):
                await interaction.response.send_message(
                    "Этот запрос уже был обработан.",
                    ephemeral=True,
                )
                return

            decisions = _get_decisions()
            message_key = str(message_id)

            # Сначала сохраняем блокировку решения на диск.
            decisions[message_key] = {
                "status": "processing",
                "applicant_id": int(applicant_id),
                "moderator_id": int(interaction.user.id),
                "result": emoji,
                "created_at": time.time(),
            }

            if not _save():
                decisions.pop(message_key, None)

                await interaction.response.send_message(
                    "Не удалось сохранить решение. "
                    "Запрос не был обработан.",
                    ephemeral=True,
                )
                return

            await interaction.response.defer(ephemeral=True)

            try:
                result = await _mark_decided(
                    interaction,
                    emoji,
                )

            except Exception:
                logger.exception(
                    "Не удалось отметить запрос поставки %s",
                    message_id,
                )

                decisions.pop(message_key, None)
                _save()

                await interaction.followup.send(
                    "Не удалось отметить запрос как обработанный. "
                    "Проверь права бота.",
                    ephemeral=True,
                )
                return

            if result is False:
                decisions.pop(message_key, None)
                _save()

                await interaction.followup.send(
                    "Не удалось завершить обработку запроса. "
                    "Проверь сообщение и права бота.",
                    ephemeral=True,
                )
                return

            decisions[message_key]["status"] = (
                "approved" if emoji == "✅" else "denied"
            )

            if not _save():
                logger.critical(
                    "Не удалось сохранить окончательное решение "
                    "по поставке %s.",
                    message_id,
                )

            requests = _get_requests()
            applicant_key = str(applicant_id)
            request_record = requests.get(applicant_key)

            if (
                isinstance(request_record, dict)
                and request_record.get("message_id") == message_id
            ):
                request_record["status"] = (
                    "approved" if emoji == "✅" else "denied"
                )
                request_record["decided_at"] = time.time()
                request_record["moderator_id"] = int(interaction.user.id)
                _save()

            await interaction.followup.send(
                result_text,
                ephemeral=True,
            )

    @discord.ui.button(
        label="Одобрить",
        style=discord.ButtonStyle.success,
        emoji="✅",
        custom_id="sup_approve",
    )
    async def approve(self, interaction, _):
        await self._decide(
            interaction,
            "✅",
            "Запрос на поставку одобрен.",
        )

    @discord.ui.button(
        label="Отказать",
        style=discord.ButtonStyle.danger,
        emoji="❌",
        custom_id="sup_deny",
    )
    async def deny(self, interaction, _):
        await self._decide(
            interaction,
            "❌",
            "Запрос на поставку отклонён.",
        )
