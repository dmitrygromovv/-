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

SUPPLY_TYPES = ("ОБ-7", "РЛС", "ВС")

SUPPLY_COOLDOWN = 60
PENDING_TIMEOUT = 86400
PROCESSING_TIMEOUT = 900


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
        logger.error("Хранилище поставок не подключено. Проверь configure_supply в main.py.")
        return False

    try:
        _save_data(_data)
        return True
    except Exception:
        logger.exception("Не удалось сохранить данные поставок.")
        return False


def _storage_section(key):
    if not _storage_ready():
        return None

    section = _data.get(key)

    if not isinstance(section, dict):
        logger.error("Некорректный формат раздела %s. Раздел восстановлен.", key)
        section = {}
        _data[key] = section

        if not _save():
            return None

    return section


def _get_requests():
    return _storage_section("supply_requests")


def _get_decisions():
    return _storage_section("supply_decisions")


def _trim_locks(lock_map, limit=500, target=400):
    if len(lock_map) <= limit:
        return

    for key, lock in list(lock_map.items()):
        if not lock.locked():
            lock_map.pop(key, None)

        if len(lock_map) <= target:
            break


def _get_lock(lock_dict, key):
    key = int(key)

    _trim_locks(lock_dict)

    lock = lock_dict.get(key)

    if lock is None:
        lock = asyncio.Lock()
        lock_dict[key] = lock

    return lock


def _check_blacklist(user_id):
    if not callable(_is_blacklisted):
        logger.error("Проверка ЧС не подключена к supply.py. Запрос заблокирован.")
        return True

    try:
        return bool(_is_blacklisted(user_id))
    except Exception:
        logger.exception("Ошибка проверки ЧС пользователя %s.", user_id)
        return True


def _reserve_request(user_id):
    requests = _get_requests()

    if requests is None:
        return False, "Хранилище заявок недоступно."

    user_key = str(user_id)
    now = time.time()

    record = requests.get(user_key)
    last_submission = 0.0

    if isinstance(record, dict):
        status = record.get("status")

        try:
            created_at = float(record.get("created_at", 0) or 0)
            last_submission = float(record.get("last_submission", 0) or 0)
        except (TypeError, ValueError, OverflowError):
            created_at = 0.0
            last_submission = 0.0

        if status == "pending":
            if now - created_at < PENDING_TIMEOUT:
                return False, "У тебя уже есть необработанный запрос на поставку."

            requests.pop(user_key, None)

        elif status == "processing":
            if now - created_at < PROCESSING_TIMEOUT:
                return False, "Твой запрос сейчас обрабатывается. Попробуй позже."

            logger.warning(
                "Сброшена зависшая обработка поставки пользователя %s.",
                user_id,
            )
            requests.pop(user_key, None)

        elif status == "approved":
            return False, "Твой запрос на поставку уже одобрен."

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

    if requests is None:
        return

    user_key = str(user_id)
    record = requests.get(user_key)

    if isinstance(record, dict) and record.get("status") == "pending":
        requests.pop(user_key, None)
        _save()


def _set_request_message(user_id, message_id):
    requests = _get_requests()

    if requests is None:
        return False

    record = requests.get(str(user_id))

    if not isinstance(record, dict) or record.get("status") != "pending":
        logger.error(
            "Не найдена активная резервная запись поставки пользователя %s.",
            user_id,
        )
        return False

    record["message_id"] = int(message_id)

    return _save()


def _is_decided(message):
    decisions = _get_decisions()

    record = None

    if decisions is not None:
        record = decisions.get(str(message.id))

    if isinstance(record, dict) and record.get("status") in ("approved", "denied"):
        return True

    if not message.embeds:
        return False

    if "Рассмотрел -" in (message.embeds[0].description or ""):
        return True

    return not bool(message.components)


async def _safe_post_panel(channel):
    if not callable(_post_panel):
        logger.error("Функция публикации панели поставок не настроена.")
        return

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
                label=item,
                value=item,
            )
            for item in SUPPLY_TYPES
        ]

        async def on_pick(sel_interaction):
            if sel_interaction.guild is None or sel_interaction.channel is None:
                await sel_interaction.response.send_message(
                    "Запрос можно отправить только на сервере.",
                    ephemeral=True,
                )
                return

            values = (sel_interaction.data or {}).get("values", [])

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
                    "Пользователи из чёрного списка не могут отправлять запросы на поставку.",
                    ephemeral=True,
                )
                return

            if not callable(_get_org):
                await sel_interaction.response.send_message(
                    "Система определения организации не настроена.",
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
                    "Не удалось определить твою организацию. Обратись в отдел кадров для проверки данных.",
                    ephemeral=True,
                )
                return

            await sel_interaction.response.defer(ephemeral=True)

            async with _get_lock(_submission_locks, user.id):
                if _check_blacklist(user.id):
                    await sel_interaction.followup.send(
                        "Ты находишься в чёрном списке. Запрос отправить нельзя.",
                        ephemeral=True,
                    )
                    return

                if not _storage_ready():
                    await sel_interaction.followup.send(
                        "Хранилище поставок не настроено. Обратись к администратору бота.",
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

                tz = _msk if _msk is not None else timezone.utc

                emb = discord.Embed(
                    title="📦 Запрос поставки",
                    description=f"Запрос поставки от {user.mention}",
                    color=discord.Color.green(),
                    timestamp=datetime.now(tz),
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

                except (discord.Forbidden, discord.HTTPException):
                    logger.exception(
                        "Не удалось отправить запрос поставки от %s",
                        user.id,
                    )

                    _release_failed_request(user.id)

                    await sel_interaction.followup.send(
                        "Бот не смог опубликовать запрос. Проверь права канала и попробуй позже.",
                        ephemeral=True,
                    )
                    return

                if not _set_request_message(user.id, message.id):
                    logger.critical(
                        "Сообщение поставки %s отправлено, но его ID не сохранён.",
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
        if interaction.guild is None or interaction.message is None:
            await interaction.response.send_message(
                "Не удалось определить сервер или запрос.",
                ephemeral=True,
            )
            return None

        if not callable(_staff_check):
            await interaction.response.send_message(
                "Проверка прав временно недоступна.",
                ephemeral=True,
            )
            return None

        try:
            allowed = await _staff_check(interaction)
        except Exception:
            logger.exception(
                "Ошибка проверки прав при обработке поставки"
            )

            await interaction.response.send_message(
                "Не удалось проверить права. Попробуй позже.",
                ephemeral=True,
            )
            return None

        if not allowed:
            await interaction.response.send_message(
                "Недостаточно прав для обработки запроса.",
                ephemeral=True,
            )
            return None

        if not callable(_parse_footer):
            await interaction.response.send_message(
                "Проверка данных запроса временно недоступна.",
                ephemeral=True,
            )
            return None

        try:
            applicant_id, request_type, _ = _parse_footer(interaction.message)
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

        return int(applicant_id)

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

            if decisions is None:
                await interaction.response.send_message(
                    "Хранилище решений недоступно.",
                    ephemeral=True,
                )
                return

            message_key = str(message_id)
            existing = decisions.get(message_key)

            if isinstance(existing, dict):
                status = existing.get("status")

                if status in ("approved", "denied"):
                    await interaction.response.send_message(
                        "Этот запрос уже был обработан.",
                        ephemeral=True,
                    )
                    return

                if status == "processing":
                    try:
                        age = time.time() - float(existing.get("created_at", 0))
                    except (TypeError, ValueError):
                        age = 0

                    if age < PROCESSING_TIMEOUT:
                        await interaction.response.send_message(
                            "Этот запрос уже обрабатывается. Попробуй позже.",
                            ephemeral=True,
                        )
                        return

            decisions[message_key] = {
                "status": "processing",
                "applicant_id": applicant_id,
                "moderator_id": int(interaction.user.id),
                "result": emoji,
                "created_at": time.time(),
            }

            if not _save():
                decisions.pop(message_key, None)

                await interaction.response.send_message(
                    "Не удалось сохранить решение. Запрос не был обработан.",
                    ephemeral=True,
                )
                return

            await interaction.response.defer(ephemeral=True)

            try:
                if not callable(_mark_decided):
                    raise RuntimeError("Функция завершения заявки не настроена.")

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
                    "Не удалось отметить запрос как обработанный. Проверь права бота.",
                    ephemeral=True,
                )
                return

            if result is False:
                decisions.pop(message_key, None)
                _save()

                await interaction.followup.send(
                    "Не удалось завершить обработку запроса. Проверь сообщение и права бота.",
                    ephemeral=True,
                )
                return

            decisions[message_key]["status"] = (
                "approved" if emoji == "✅" else "denied"
            )
            decisions[message_key]["decided_at"] = time.time()

            if not _save():
                logger.critical(
                    "Не удалось сохранить окончательное решение по поставке %s.",
                    message_id,
                )

            requests = _get_requests()

            request_record = (
                requests.get(str(applicant_id))
                if requests is not None
                else None
            )

            if (
                isinstance(request_record, dict)
                and request_record.get("message_id") == message_id
            ):
                request_record["status"] = (
                    "approved" if emoji == "✅" else "denied"
                )
                request_record["decided_at"] = time.time()
                request_record["moderator_id"] = int(interaction.user.id)

                if not _save():
                    logger.error(
                        "Не удалось сохранить статус запроса поставки %s.",
                        message_id,
                    )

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