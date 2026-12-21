
import asyncio
import logging
import time
from datetime import datetime, timezone

import discord
from discord import ui

from cogs.base import BaseView, BaseModal


logger = logging.getLogger("rmrp_bot")

_wh_temp = None
_post_panel = None
_warehouse_panel_embed = None
_staff_check = None
_parse_footer = None
_find_channel = None
_get_static = None
_mark_decided = None
_msk = None

_data = None
_save_data = None

_decision_locks = {}
_decided_messages = set()
_temp_locks = {}
_last_submission = {}

TEMP_TTL = 600
REQUEST_TTL = 86400
SUBMISSION_COOLDOWN = 30

WAREHOUSE_FIELDS_1 = (
    "Аптечки",
    "Сотики",
    "Оружие",
    "Материалы",
    "Обезбол",
)

WAREHOUSE_FIELDS_2 = (
    "Дефики",
    "Другое",
)


def configure_warehouse(
    wh_temp,
    post_panel,
    warehouse_panel_embed,
    staff_check,
    parse_footer,
    find_channel,
    get_static,
    mark_decided,
    msk,
    data=None,
    save_data=None,
):
    global _wh_temp, _post_panel, _warehouse_panel_embed
    global _staff_check, _parse_footer, _find_channel
    global _get_static, _mark_decided, _msk
    global _data, _save_data

    _wh_temp = wh_temp
    _post_panel = post_panel
    _warehouse_panel_embed = warehouse_panel_embed
    _staff_check = staff_check
    _parse_footer = parse_footer
    _find_channel = find_channel
    _get_static = get_static
    _mark_decided = mark_decided
    _msk = msk

    _data = data
    _save_data = save_data


def _storage_ready():
    return isinstance(_data, dict) and callable(_save_data)


def _save():
    if not _storage_ready():
        logger.error("Хранилище склада не подключено.")
        return False

    try:
        _save_data(_data)
        return True
    except Exception:
        logger.exception("Не удалось сохранить данные склада.")
        return False


def _get_decisions():
    if not _storage_ready():
        return None

    decisions = _data.setdefault("warehouse_decisions", {})

    if not isinstance(decisions, dict):
        decisions = {}
        _data["warehouse_decisions"] = decisions

    return decisions


def _get_requests():
    if not _storage_ready():
        return None

    requests = _data.setdefault("warehouse_requests", {})

    if not isinstance(requests, dict):
        requests = {}
        _data["warehouse_requests"] = requests

    return requests


def _cleanup_locks(lock_dict, limit=500, target=400):
    if len(lock_dict) <= limit:
        return

    for key, lock in list(lock_dict.items()):
        if not lock.locked():
            lock_dict.pop(key, None)

        if len(lock_dict) <= target:
            break


def _get_decision_lock(message_id):
    _cleanup_locks(_decision_locks)

    lock = _decision_locks.get(message_id)

    if lock is None:
        lock = asyncio.Lock()
        _decision_locks[message_id] = lock

    return lock


def _get_temp_lock(user_id):
    _cleanup_locks(_temp_locks)

    lock = _temp_locks.get(user_id)

    if lock is None:
        lock = asyncio.Lock()
        _temp_locks[user_id] = lock

    return lock


def _is_decided(message):
    if message.id in _decided_messages:
        return True

    decisions = _get_decisions()

    if decisions is not None:
        if str(message.id) in decisions:
            return True

    if message.embeds:
        description = message.embeds[0].description or ""

        if "Рассмотрел -" in description:
            return True

    if not message.components:
        return True

    return False


def _clean(value):
    return str(value or "").strip()


def _cleanup_temp():
    if not isinstance(_wh_temp, dict):
        return

    now = time.monotonic()

    for user_id, temp_data in list(_wh_temp.items()):
        if not isinstance(temp_data, dict):
            _wh_temp.pop(user_id, None)
            continue

        created_at = temp_data.get("created_at")

        if not isinstance(created_at, (int, float)):
            _wh_temp.pop(user_id, None)
            continue

        if now - created_at > TEMP_TTL:
            _wh_temp.pop(user_id, None)


def _temp_data_valid(temp_data):
    if not isinstance(temp_data, dict):
        return False

    created_at = temp_data.get("created_at")

    if not isinstance(created_at, (int, float)):
        return False

    if time.monotonic() - created_at > TEMP_TTL:
        return False

    values = temp_data.get("values")

    if not isinstance(values, dict):
        return False

    if not isinstance(temp_data.get("guild_id"), int):
        return False

    if not isinstance(temp_data.get("channel_id"), int):
        return False

    return True


def _reserve_request(user_id):
    requests = _get_requests()

    if requests is None:
        return False, "Хранилище склада недоступно."

    key = str(user_id)
    current = requests.get(key)
    now = time.time()

    if isinstance(current, dict):
        status = current.get("status")
        created_at = current.get("created_at", 0)

        if status in ("pending", "processing"):
            if now - created_at < REQUEST_TTL:
                return (
                    False,
                    "У тебя уже есть запрос склада на рассмотрении.",
                )

            requests.pop(key, None)

    last = _last_submission.get(user_id, 0)

    if now - last < SUBMISSION_COOLDOWN:
        remaining = max(
            1,
            int(SUBMISSION_COOLDOWN - (now - last)),
        )

        return (
            False,
            f"Подожди {remaining} сек. перед повторной отправкой.",
        )

    requests[key] = {
        "status": "pending",
        "created_at": now,
        "message_id": None,
    }

    if not _save():
        requests.pop(key, None)
        return False, "Не удалось сохранить запрос. Попробуй позже."

    _last_submission[user_id] = now

    if len(_last_submission) > 1000:
        cutoff = now - SUBMISSION_COOLDOWN

        for old_user_id, timestamp in list(_last_submission.items()):
            if timestamp < cutoff:
                _last_submission.pop(old_user_id, None)

    return True, None


def _release_request(user_id):
    requests = _get_requests()

    if requests is None:
        return

    current = requests.get(str(user_id))

    if isinstance(current, dict) and current.get("status") == "pending":
        requests.pop(str(user_id), None)
        _save()


def _save_request_message(user_id, message_id):
    requests = _get_requests()

    if requests is None:
        return False

    current = requests.get(str(user_id))

    if not isinstance(current, dict):
        current = {}

    current["status"] = "pending"
    current["created_at"] = time.time()
    current["message_id"] = message_id

    requests[str(user_id)] = current

    return _save()


def _set_decision(message_id, applicant_id, executor_id, status):
    decisions = _get_decisions()

    if decisions is None:
        return False

    key = str(message_id)

    if key in decisions:
        return False

    decisions[key] = {
        "status": status,
        "applicant_id": applicant_id,
        "executor_id": executor_id,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }

    if not _save():
        decisions.pop(key, None)
        return False

    return True


def _remove_decision(message_id):
    decisions = _get_decisions()

    if decisions is None:
        return False

    decisions.pop(str(message_id), None)
    return _save()


def _update_decision_status(message_id, status):
    decisions = _get_decisions()

    if decisions is None:
        return False

    record = decisions.get(str(message_id))

    if not isinstance(record, dict):
        return False

    record["status"] = status
    record["timestamp"] = datetime.now(timezone.utc).isoformat()

    return _save()


def _update_request_status(applicant_id, message_id, status):
    requests = _get_requests()

    if requests is None:
        return False

    requests[str(applicant_id)] = {
        "status": status,
        "message_id": message_id,
        "created_at": time.time(),
    }

    return _save()


async def _safe_post_panel(channel):
    if not callable(_post_panel):
        logger.error("Функция публикации панели склада не настроена.")
        return

    try:
        await _post_panel(
            channel,
            "warehouse",
            _warehouse_panel_embed,
            WarehousePanelView(),
        )
    except Exception:
        logger.exception(
            "Не удалось опубликовать панель склада в канале %s",
            getattr(channel, "id", "unknown"),
        )


async def _safe_post_panel(channel):
    if not callable(_post_panel):
        logger.error("Функция публикации панели склада не настроена.")
        return

    try:
        await _post_panel(
            channel,
            "warehouse",
            _warehouse_panel_embed,
            WarehousePanelView(),
        )
    except Exception:
        logger.exception(
            "Не удалось опубликовать панель склада в канале %s",
            getattr(channel, "id", "unknown"),
        )

class WarehouseModal1(BaseModal):
    def __init__(self):
        super().__init__(title="Запрос склада — часть 1 из 2")

        self.add_item(
            ui.TextInput(
                label="Аптечки",
                max_length=100,
                required=False,
                placeholder="кол-во или —",
            )
        )

        self.add_item(
            ui.TextInput(
                label="Сотики",
                max_length=100,
                required=False,
                placeholder="кол-во или —",
            )
        )

        self.add_item(
            ui.TextInput(
                label="Оружие",
                max_length=100,
                required=False,
                placeholder="кол-во или —",
            )
        )

        self.add_item(
            ui.TextInput(
                label="Материалы",
                max_length=100,
                required=False,
                placeholder="кол-во или —",
            )
        )

        self.add_item(
            ui.TextInput(
                label="Обезбол",
                max_length=100,
                required=False,
                placeholder="кол-во или —",
            )
        )

    async def on_submit(self, interaction):
        if interaction.guild is None or interaction.channel is None:
            await interaction.response.send_message(
                "Запрос склада можно отправить только на сервере.",
                ephemeral=True,
            )
            return

        if not isinstance(_wh_temp, dict):
            await interaction.response.send_message(
                "Временное хранилище склада не настроено.",
                ephemeral=True,
            )
            return

        user_id = interaction.user.id

        async with _get_temp_lock(user_id):
            _cleanup_temp()

            _wh_temp[user_id] = {
                "values": {
                    "Аптечки": _clean(self.children[0].value),
                    "Сотики": _clean(self.children[1].value),
                    "Оружие": _clean(self.children[2].value),
                    "Материалы": _clean(self.children[3].value),
                    "Обезбол": _clean(self.children[4].value),
                },
                "guild_id": interaction.guild.id,
                "channel_id": interaction.channel.id,
                "created_at": time.monotonic(),
            }

        await interaction.response.send_message(
            "Часть 1 сохранена! Нажми кнопку, чтобы заполнить часть 2 "
            "(Дефики, Другое).",
            ephemeral=True,
            view=WarehouseStep2View(),
        )


class WarehouseStep2View(BaseView):
    def __init__(self):
        super().__init__(timeout=300)

    @discord.ui.button(
        label="Заполнить часть 2",
        style=discord.ButtonStyle.primary,
        emoji="➡️",
        custom_id="wh_step2_btn",
    )
    async def step2(self, interaction, _):
        if not isinstance(_wh_temp, dict):
            await interaction.response.send_message(
                "Временное хранилище склада недоступно.",
                ephemeral=True,
            )
            return

        _cleanup_temp()

        temp_data = _wh_temp.get(interaction.user.id)

        if not _temp_data_valid(temp_data):
            _wh_temp.pop(interaction.user.id, None)

            await interaction.response.send_message(
                "Данные первой части не найдены или срок их хранения истёк. "
                "Начни заново с кнопки «Запросить склад».",
                ephemeral=True,
            )
            return

        if (
            interaction.guild is None
            or interaction.guild.id != temp_data.get("guild_id")
            or interaction.channel is None
            or interaction.channel.id != temp_data.get("channel_id")
        ):
            await interaction.response.send_message(
                "Продолжить запрос можно только в том же канале сервера.",
                ephemeral=True,
            )
            return

        await interaction.response.send_modal(WarehouseModal2())


class WarehouseModal2(BaseModal):
    def __init__(self):
        super().__init__(title="Запрос склада — часть 2 из 2")

        self.add_item(
            ui.TextInput(
                label="Дефики",
                max_length=100,
                required=False,
                placeholder="кол-во или —",
            )
        )

        self.add_item(
            ui.TextInput(
                label="Другое",
                style=discord.TextStyle.paragraph,
                max_length=200,
                required=False,
            )
        )

    async def on_submit(self, interaction):
        if interaction.guild is None or interaction.channel is None:
            await interaction.response.send_message(
                "Запрос можно завершить только на сервере.",
                ephemeral=True,
            )
            return

        if not isinstance(_wh_temp, dict):
            await interaction.response.send_message(
                "Временное хранилище склада недоступно.",
                ephemeral=True,
            )
            return

        if not _storage_ready():
            await interaction.response.send_message(
                "Хранилище запросов склада недоступно.",
                ephemeral=True,
            )
            return

        user = interaction.user
        user_id = user.id

        async with _get_temp_lock(user_id):
            _cleanup_temp()

            temp_data = _wh_temp.get(user_id)

            if not _temp_data_valid(temp_data):
                _wh_temp.pop(user_id, None)

                await interaction.response.send_message(
                    "Данные первой части не найдены или срок их хранения истёк. "
                    "Начни заново с кнопки «Запросить склад».",
                    ephemeral=True,
                )
                return

            if (
                interaction.guild.id != temp_data.get("guild_id")
                or interaction.channel.id != temp_data.get("channel_id")
            ):
                await interaction.response.send_message(
                    "Продолжить запрос можно только в исходном канале.",
                    ephemeral=True,
                )
                return

            values = {
                field: _clean(temp_data["values"].get(field))
                for field in WAREHOUSE_FIELDS_1
            }

            values["Дефики"] = _clean(self.children[0].value)
            values["Другое"] = _clean(self.children[1].value)

            if not any(values.values()):
                await interaction.response.send_message(
                    "Запрос пустой. Укажи хотя бы одну позицию.",
                    ephemeral=True,
                )
                return

            allowed, error = _reserve_request(user_id)

            if not allowed:
                await interaction.response.send_message(
                    error,
                    ephemeral=True,
                )
                return

            embed = discord.Embed(
                title="🎒 Запрос склада",
                description=f"Запрос склада от {user.mention}",
                color=discord.Color.orange(),
                timestamp=datetime.now(timezone.utc),
            )

            embed.set_author(
                name=user.display_name,
                icon_url=user.display_avatar.url,
            )

            for field_name, value in values.items():
                embed.add_field(
                    name=field_name,
                    value=value or "—",
                    inline=True,
                )

            embed.set_footer(
                text=f"ID заявителя: {user.id} • Тип: СКЛАД"
            )

            await interaction.response.defer(ephemeral=True)

            try:
                sent_message = await interaction.channel.send(
                    content=user.mention,
                    embed=embed,
                    view=WarehouseDecideView(),
                    allowed_mentions=discord.AllowedMentions.none(),
                )

            except discord.Forbidden:
                _release_request(user_id)

                await interaction.followup.send(
                    "Бот не может опубликовать запрос. "
                    "Проверь права на отправку сообщений и встраивание ссылок.",
                    ephemeral=True,
                )
                return

            except discord.HTTPException:
                logger.exception(
                    "Не удалось отправить запрос склада от %s",
                    user_id,
                )

                _release_request(user_id)

                await interaction.followup.send(
                    "Не удалось отправить запрос. Попробуй позже.",
                    ephemeral=True,
                )
                return

            if not _save_request_message(user_id, sent_message.id):
                logger.error(
                    "Запрос склада %s отправлен, но его message_id "
                    "не удалось сохранить.",
                    sent_message.id,
                )

            _wh_temp.pop(user_id, None)

            await interaction.followup.send(
                "Запрос склада отправлен на рассмотрение!",
                ephemeral=True,
            )

            asyncio.create_task(
                _safe_post_panel(interaction.channel)
            )


class WarehousePanelView(BaseView):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label="Запросить склад",
        style=discord.ButtonStyle.primary,
        emoji="🪓",
        custom_id="wh_request_btn",
    )
    async def request(self, interaction, _):
        await interaction.response.send_modal(WarehouseModal1())


class WarehouseDecideView(BaseView):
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
                "Ошибка проверки прав при рассмотрении запроса склада"
            )

            await interaction.response.send_message(
                "Не удалось проверить права. Попробуй позже.",
                ephemeral=True,
            )
            return None

        if not allowed:
            if not interaction.response.is_done():
                await interaction.response.send_message(
                    "У тебя нет прав для рассмотрения запросов склада.",
                    ephemeral=True,
                )
            return None

        try:
            applicant_id, request_type, embed = _parse_footer(
                interaction.message
            )

        except Exception:
            logger.exception(
                "Не удалось разобрать запрос склада %s",
                interaction.message.id,
            )
            applicant_id = None
            request_type = None
            embed = None

        if (
            applicant_id is None
            or request_type != "СКЛАД"
            or embed is None
        ):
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

        return applicant_id, embed

    @discord.ui.button(
        label="Одобрить",
        style=discord.ButtonStyle.success,
        emoji="✅",
        custom_id="wh_approve",
    )
    async def approve(self, interaction, _):
        result = await self._common(interaction)

        if result is None:
            return

        applicant_id, embed = result
        message = interaction.message
        message_id = message.id

        async with _get_decision_lock(message_id):
            if _is_decided(message):
                await interaction.response.send_message(
                    "Этот запрос уже был обработан.",
                    ephemeral=True,
                )
                return

            await interaction.response.defer(ephemeral=True)

            try:
                member = (
                    interaction.guild.get_member(applicant_id)
                    or await interaction.guild.fetch_member(applicant_id)
                )

            except discord.NotFound:
                await interaction.followup.send(
                    "Заявитель больше не состоит на сервере.",
                    ephemeral=True,
                )
                return

            except discord.Forbidden:
                await interaction.followup.send(
                    "Бот не может получить данные заявителя.",
                    ephemeral=True,
                )
                return

            except discord.HTTPException:
                logger.exception(
                    "Не удалось получить участника %s",
                    applicant_id,
                )

                await interaction.followup.send(
                    "Не удалось получить заявителя. Попробуй позже.",
                    ephemeral=True,
                )
                return

            if member.bot:
                await interaction.followup.send(
                    "Нельзя оформить выдачу для бота.",
                    ephemeral=True,
                )
                return

            try:
                audit_channel = _find_channel(
                    interaction.guild,
                    "аудит склада",
                )

            except Exception:
                logger.exception("Ошибка поиска канала аудита склада")
                audit_channel = None

            if audit_channel is None:
                await interaction.followup.send(
                    "Не найден канал «Аудит склада». "
                    "Проверь ID канала и настройки бота. "
                    "Запрос оставлен без решения.",
                    ephemeral=True,
                )
                return

            items = "\n".join(
                f"**{field.name}:** {field.value}"
                for field in embed.fields
            ) or "Позиции не указаны"

            if len(items) > 4000:
                items = items[:3990] + "\n…"

            try:
                moderator_static = (
                    _get_static(interaction.user.id) or "Не указан"
                )
                applicant_static = (
                    _get_static(applicant_id) or "Не указан"
                )

            except Exception:
                logger.exception(
                    "Не удалось получить статики для аудита склада"
                )

                await interaction.followup.send(
                    "Не удалось получить кадровые данные. "
                    "Запрос оставлен без решения.",
                    ephemeral=True,
                )
                return

            audit_embed = discord.Embed(
                title="🪓 ВЫДАЧА СО СКЛАДА",
                description=(
                    f"{interaction.user.mention} "
                    f"(`{moderator_static}`) одобрил запрос для "
                    f"{member.mention} (`{applicant_static}`):"
                ),
                color=discord.Color.orange(),
                timestamp=datetime.now(timezone.utc),
            )

            audit_embed.add_field(
                name="Запрошено",
                value=items,
                inline=False,
            )

            audit_embed.set_footer(
                text="Аудит склада • ВС РФ"
            )

            # Фиксируем начало обработки до отправки аудита.
            if not _set_decision(
                message_id,
                applicant_id,
                interaction.user.id,
                "processing",
            ):
                await interaction.followup.send(
                    "Не удалось сохранить решение или запрос уже обработан. "
                    "Повторная обработка заблокирована.",
                    ephemeral=True,
                )
                return

            try:
                await audit_channel.send(
                    embed=audit_embed,
                    allowed_mentions=discord.AllowedMentions.none(),
                )

            except discord.Forbidden:
                _remove_decision(message_id)

                await interaction.followup.send(
                    "Нет прав на отправку сообщения в канал аудита склада. "
                    "Запрос оставлен без решения.",
                    ephemeral=True,
                )
                return

            except discord.HTTPException:
                logger.exception(
                    "Не удалось записать выдачу в аудит склада"
                )

                _remove_decision(message_id)

                await interaction.followup.send(
                    "Не удалось записать выдачу в аудит склада. "
                    "Запрос оставлен без решения.",
                    ephemeral=True,
                )
                return

            # После успешной записи в аудит повторное одобрение запрещено.
            if not _update_decision_status(message_id, "approved"):
                logger.critical(
                    "Не удалось сохранить финальный статус одобрения "
                    "запроса склада %s",
                    message_id,
                )

            _decided_messages.add(message_id)

            if not _update_request_status(
                applicant_id,
                message_id,
                "approved",
            ):
                logger.error(
                    "Не удалось обновить статус запроса склада %s",
                    message_id,
                )

            try:
                marked = await _mark_decided(
                    interaction,
                    "✅",
                )

            except Exception:
                logger.exception(
                    "Не удалось обновить одобренный запрос склада %s",
                    message_id,
                )

                await interaction.followup.send(
                    "Запись в аудит добавлена, но не удалось обновить "
                    "сам запрос. Повторное одобрение заблокировано. "
                    "Проверь сообщение вручную.",
                    ephemeral=True,
                )
                return

            if marked is False:
                await interaction.followup.send(
                    "Запись в аудит добавлена, но не удалось завершить "
                    "обновление запроса. Проверь сообщение вручную.",
                    ephemeral=True,
                )
                return

            await interaction.followup.send(
                f"Запрос одобрен. Запись добавлена в аудит склада. "
                f"Заявитель: {member.mention}",
                ephemeral=True,
            )

    @discord.ui.button(
        label="Отказать",
        style=discord.ButtonStyle.danger,
        emoji="❌",
        custom_id="wh_deny",
    )
    async def deny(self, interaction, _):
        result = await self._common(interaction)

        if result is None:
            return

        applicant_id, _ = result
        message_id = interaction.message.id

        async with _get_decision_lock(message_id):
            if _is_decided(interaction.message):
                await interaction.response.send_message(
                    "Этот запрос уже был обработан.",
                    ephemeral=True,
                )
                return

            await interaction.response.defer(ephemeral=True)

            if not _set_decision(
                message_id,
                applicant_id,
                interaction.user.id,
                "denied",
            ):
                await interaction.followup.send(
                    "Не удалось сохранить решение или запрос уже обработан.",
                    ephemeral=True,
                )
                return

            _decided_messages.add(message_id)

            if not _update_request_status(
                applicant_id,
                message_id,
                "denied",
            ):
                logger.error(
                    "Не удалось обновить статус отклонённого запроса %s",
                    message_id,
                )

            try:
                marked = await _mark_decided(
                    interaction,
                    "❌",
                )

            except Exception:
                logger.exception(
                    "Не удалось отклонить запрос склада %s",
                    message_id,
                )

                await interaction.followup.send(
                    "Решение сохранено, но не удалось обновить сообщение. "
                    "Проверь права бота.",
                    ephemeral=True,
                )
                return

            if marked is False:
                await interaction.followup.send(
                    "Решение сохранено, но не удалось завершить "
                    "обработку запроса.",
                    ephemeral=True,
                )
                return

            await interaction.followup.send(
                "Запрос склада отклонён.",
                ephemeral=True,
            )
