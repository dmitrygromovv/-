
import asyncio
import logging
import time
from datetime import datetime, timezone

import discord
from discord import ui

from cogs.base import BaseView, BaseModal


logger = logging.getLogger("rmrp_bot")

_get_saved_name = None
_clean_name = None
_get_static = None
_post_panel = None
_vacation_panel_embed = None
_staff_check = None
_parse_footer = None
_batch_edit = None
_mark_decided = None
_msk = None

_data = None
_save_data = None
_is_blacklisted = None
_audit_send = None

_decision_locks = {}
_submission_locks = {}
_decided_messages = set()

VACATION_COOLDOWN = 60
PENDING_TIMEOUT = 24 * 60 * 60


def configure_vacation(
    get_saved_name,
    clean_name,
    get_static,
    post_panel,
    vacation_panel_embed,
    staff_check,
    parse_footer,
    batch_edit,
    mark_decided,
    msk,
    data=None,
    save_data=None,
    is_blacklisted=None,
    audit_send=None,
):
    global _get_saved_name, _clean_name, _get_static
    global _post_panel, _vacation_panel_embed
    global _staff_check, _parse_footer, _batch_edit
    global _mark_decided, _msk
    global _data, _save_data, _is_blacklisted, _audit_send

    _get_saved_name = get_saved_name
    _clean_name = clean_name
    _get_static = get_static
    _post_panel = post_panel
    _vacation_panel_embed = vacation_panel_embed
    _staff_check = staff_check
    _parse_footer = parse_footer
    _batch_edit = batch_edit
    _mark_decided = mark_decided
    _msk = msk

    _data = data
    _save_data = save_data
    _is_blacklisted = is_blacklisted
    _audit_send = audit_send


def _storage_ready():
    return isinstance(_data, dict) and callable(_save_data)


def _save():
    if not _storage_ready():
        logger.error(
            "Хранилище отпусков не подключено. "
            "Проверь configure_vacation в main.py."
        )
        return False

    try:
        _save_data(_data)
        return True
    except Exception:
        logger.exception("Не удалось сохранить данные отпусков.")
        return False


def _get_requests():
    if not isinstance(_data, dict):
        return {}

    requests = _data.setdefault("vacation_requests", {})

    if not isinstance(requests, dict):
        logger.error("Некорректный формат vacation_requests.")
        requests = {}
        _data["vacation_requests"] = requests

    return requests


def _get_decisions():
    if not isinstance(_data, dict):
        return {}

    decisions = _data.setdefault("vacation_decisions", {})

    if not isinstance(decisions, dict):
        logger.error("Некорректный формат vacation_decisions.")
        decisions = {}
        _data["vacation_decisions"] = decisions

    return decisions


def _get_lock(lock_dict, key):
    key = int(key)
    lock = lock_dict.get(key)

    if lock is None:
        # Не удаляем занятые блокировки: это могло бы создать гонку.
        if len(lock_dict) > 500:
            for old_key, old_lock in list(lock_dict.items()):
                if not old_lock.locked():
                    lock_dict.pop(old_key, None)
                if len(lock_dict) <= 300:
                    break
        lock = asyncio.Lock()
        lock_dict[key] = lock

    return lock


def _clean(value):
    return str(value or "").strip()


def _check_blacklist(user_id):
    if not callable(_is_blacklisted):
        logger.error(
            "Проверка ЧС не подключена к vacation.py. "
            "Отправка заявки заблокирована."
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


def _is_persistently_decided(message_id):
    return str(message_id) in _get_decisions()


def _is_decided(message):
    if message.id in _decided_messages:
        return True

    if _is_persistently_decided(message.id):
        return True

    if not message.embeds:
        return False

    description = message.embeds[0].description or ""

    if "Рассмотрел -" in description:
        return True

    if not message.components:
        return True

    return False


def _reserve_request(user_id):
    requests = _get_requests()
    user_key = str(user_id)
    now = time.time()

    record = requests.get(user_key)

    if isinstance(record, dict):
        status = record.get("status")
        try:
            created_at = float(record.get("created_at", 0) or 0)
            last_submission = float(
                record.get("last_submission", 0) or 0
            )
        except (TypeError, ValueError):
            logger.warning("Повреждена запись отпуска пользователя %s.", user_id)
            requests.pop(user_key, None)
            created_at = 0
            last_submission = 0

        if status in ("pending", "processing"):
            if now - created_at < PENDING_TIMEOUT:
                return (
                    False,
                    "У тебя уже есть необработанная заявка на отпуск.",
                )

            requests.pop(user_key, None)
    else:
        last_submission = 0

    remaining = VACATION_COOLDOWN - (now - last_submission)

    if remaining > 0:
        return (
            False,
            f"Повторную заявку можно отправить через "
            f"{int(remaining) + 1} сек.",
        )

    requests[user_key] = {
        "status": "pending",
        "created_at": now,
        "last_submission": now,
        "message_id": None,
    }

    if not _save():
        requests.pop(user_key, None)
        return False, "Не удалось сохранить заявку. Попробуй позже."

    return True, None


def _release_failed_request(user_id):
    requests = _get_requests()
    requests.pop(str(user_id), None)
    _save()


def _set_request_message(user_id, message_id):
    record = _get_requests().get(str(user_id))

    if not isinstance(record, dict):
        logger.error(
            "Не найдена запись заявки на отпуск пользователя %s.",
            user_id,
        )
        return False

    record["message_id"] = int(message_id)
    return _save()


def _batch_edit_success(result):
    """
    В main.py batch_edit возвращает (roles_ok, nick_ok).
    Для отпуска важно успешное изменение ника.
    """
    if isinstance(result, tuple):
        return len(result) >= 2 and bool(result[1])

    return bool(result)


async def _safe_post_panel(channel):
    if not callable(_post_panel):
        logger.error("Функция публикации панели отпусков не настроена.")
        return

    try:
        await _post_panel(
            channel,
            "vacation",
            _vacation_panel_embed,
            VacationPanelView(),
        )
    except Exception:
        logger.exception(
            "Не удалось опубликовать панель отпусков в канале %s",
            getattr(channel, "id", "unknown"),
        )


async def _send_vacation_audit(interaction, applicant_id, status, message):
    if not callable(_audit_send):
        logger.error("Аудит отпусков не подключён к vacation.py.")
        return False

    member = interaction.guild.get_member(applicant_id)
    if member is None:
        try:
            member = await interaction.guild.fetch_member(applicant_id)
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            logger.exception(
                "Не удалось получить участника %s для аудита отпуска.",
                applicant_id,
            )
            return False

    static = "Не указан"
    try:
        static = _get_static(applicant_id) or "Не указан"
    except Exception:
        logger.exception("Не удалось получить статик участника %s.", applicant_id)

    description = (
        f"{interaction.user.mention} "
        f"{'одобрил' if status == 'approved' else 'отклонил'} "
        f"запрос на отпуск участника {member.mention}."
    )

    try:
        result = await _audit_send(
            interaction.guild,
            "ОТПУСК",
            interaction.user,
            member,
            description,
            static,
            "Запрос на отпуск",
            extra_fields=[
                ("Решение", "Одобрено" if status == "approved" else "Отклонено"),
                ("ID заявки", str(message.id)),
            ],
        )
        if not result:
            logger.error("Аудит решения по отпуску %s не отправлен.", message.id)
            return False
        return True
    except Exception:
        logger.exception("Ошибка отправки аудита отпуска %s.", message.id)
        return False


class VacationModal(BaseModal):
    def __init__(self):
        super().__init__(title="Запрос отпуска")

        self.add_item(
            ui.TextInput(
                label="На какое время отпуск",
                max_length=64,
                placeholder="с 01.01.2026 до 01.02.2026",
                required=True,
            )
        )

        self.add_item(
            ui.TextInput(
                label="Причина",
                style=discord.TextStyle.paragraph,
                max_length=200,
                required=True,
            )
        )

    async def on_submit(self, interaction):
        if interaction.guild is None or interaction.channel is None:
            await interaction.response.send_message(
                "Запрос отпуска можно отправить только на сервере.",
                ephemeral=True,
            )
            return

        period = _clean(self.children[0].value)
        reason = _clean(self.children[1].value)

        if not 3 <= len(period) <= 64:
            await interaction.response.send_message(
                "Укажи корректный период отпуска.",
                ephemeral=True,
            )
            return

        if not 3 <= len(reason) <= 200:
            await interaction.response.send_message(
                "Укажи причину отпуска длиной от 3 до 200 символов.",
                ephemeral=True,
            )
            return

        if not all(
            callable(function)
            for function in (
                _get_saved_name,
                _clean_name,
                _get_static,
                _post_panel,
            )
        ):
            await interaction.response.send_message(
                "Система отпусков временно недоступна.",
                ephemeral=True,
            )
            return

        if not _storage_ready():
            await interaction.response.send_message(
                "Хранилище отпусков не настроено. "
                "Обратись к администратору бота.",
                ephemeral=True,
            )
            return

        user = interaction.user

        if _check_blacklist(user.id):
            await interaction.response.send_message(
                "Пользователи из чёрного списка не могут "
                "отправлять заявки на отпуск.",
                ephemeral=True,
            )
            return

        try:
            saved_name = _get_saved_name(user.id)
            name = saved_name or _clean_name(user)
            static = _get_static(user.id) or "Не указан"
        except Exception:
            logger.exception(
                "Не удалось получить кадровые данные участника %s",
                user.id,
            )
            await interaction.response.send_message(
                "Не удалось получить твои кадровые данные. "
                "Обратись в отдел кадров.",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)

        async with _get_lock(_submission_locks, user.id):
            if _check_blacklist(user.id):
                await interaction.followup.send(
                    "Ты находишься в чёрном списке. "
                    "Отправка заявки запрещена.",
                    ephemeral=True,
                )
                return

            reserved, error_text = _reserve_request(user.id)

            if not reserved:
                await interaction.followup.send(
                    error_text,
                    ephemeral=True,
                )
                return

            timestamp = (
                datetime.now(_msk)
                if _msk is not None
                else datetime.now(timezone.utc)
            )

            emb = discord.Embed(
                title="🏖 Запрос отпуска",
                description=f"Запрос отпуска от {user.mention}",
                color=discord.Color.gold(),
                timestamp=timestamp,
            )

            emb.set_author(
                name=user.display_name,
                icon_url=user.display_avatar.url,
            )

            emb.add_field(
                name="Имя Фамилия",
                value=str(name)[:1024] or "Не указано",
                inline=False,
            )

            emb.add_field(
                name="Статик",
                value=str(static)[:1024] or "Не указан",
                inline=False,
            )

            emb.add_field(
                name="Отпуск",
                value=period,
                inline=False,
            )

            emb.add_field(
                name="Причина",
                value=reason,
                inline=False,
            )

            emb.set_footer(
                text=f"ID заявителя: {user.id} • Тип: ОТПУСК"
            )

            try:
                message = await interaction.channel.send(
                    embed=emb,
                    view=VacationDecideView(),
                    allowed_mentions=discord.AllowedMentions.none(),
                )

            except discord.Forbidden:
                _release_failed_request(user.id)

                await interaction.followup.send(
                    "Бот не может отправить запрос. "
                    "Проверь права на отправку сообщений и "
                    "встраивание ссылок.",
                    ephemeral=True,
                )
                return

            except discord.HTTPException:
                _release_failed_request(user.id)

                logger.exception(
                    "Ошибка публикации запроса отпуска от участника %s",
                    user.id,
                )

                await interaction.followup.send(
                    "Не удалось отправить запрос. Попробуй позже.",
                    ephemeral=True,
                )
                return

            if not _set_request_message(user.id, message.id):
                logger.critical(
                    "Заявка на отпуск %s опубликована, "
                    "но ID сообщения не удалось сохранить.",
                    message.id,
                )

            await interaction.followup.send(
                "Запрос на отпуск отправлен на рассмотрение!",
                ephemeral=True,
            )

            asyncio.create_task(
                _safe_post_panel(interaction.channel)
            )


class VacationPanelView(BaseView):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label="Запросить отпуск",
        style=discord.ButtonStyle.primary,
        emoji="🏖",
        custom_id="vac_request_btn",
    )
    async def request(self, interaction, _):
        await interaction.response.send_modal(VacationModal())


class VacationDecideView(BaseView):
    def __init__(self):
        super().__init__(timeout=None)

    async def _common(self, interaction):
        if interaction.guild is None or interaction.message is None:
            await interaction.response.send_message(
                "Не удалось определить сервер или сообщение.",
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
                "Ошибка проверки прав при рассмотрении отпуска"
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
                    "У тебя нет прав для рассмотрения заявок.",
                    ephemeral=True,
                )
            return None

        try:
            applicant_id, request_type, _ = _parse_footer(
                interaction.message
            )
        except Exception:
            logger.exception(
                "Не удалось разобрать запрос отпуска %s",
                interaction.message.id,
            )
            applicant_id = None
            request_type = None

        if applicant_id is None or request_type != "ОТПУСК":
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

    async def _finish_decision(
        self,
        interaction,
        emoji,
        success_text,
    ):
        applicant_id = await self._common(interaction)

        if applicant_id is None:
            return

        message_id = interaction.message.id

        async with _get_lock(_decision_locks, message_id):
            try:
                message = await interaction.channel.fetch_message(
                    message_id
                )
            except discord.NotFound:
                await interaction.response.send_message(
                    "Сообщение с заявкой не найдено.",
                    ephemeral=True,
                )
                return
            except discord.Forbidden:
                await interaction.response.send_message(
                    "У бота нет доступа к сообщению заявки.",
                    ephemeral=True,
                )
                return
            except discord.HTTPException:
                logger.exception(
                    "Не удалось проверить сообщение отпуска %s",
                    message_id,
                )
                await interaction.response.send_message(
                    "Не удалось проверить состояние заявки.",
                    ephemeral=True,
                )
                return

            if _is_decided(message):
                await interaction.response.send_message(
                    "Этот запрос уже был обработан.",
                    ephemeral=True,
                )
                return

            if not _storage_ready():
                await interaction.response.send_message(
                    "Хранилище решений не настроено. "
                    "Обработка заявки заблокирована.",
                    ephemeral=True,
                )
                return

            decisions = _get_decisions()
            message_key = str(message_id)

            # Сначала фиксируем начало обработки на диске.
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
                    "Заявка не была обработана.",
                    ephemeral=True,
                )
                return

            await interaction.response.defer(ephemeral=True)

            member = interaction.guild.get_member(applicant_id)

            if emoji == "✅":
                try:
                    member = (
                        interaction.guild.get_member(applicant_id)
                        or await interaction.guild.fetch_member(applicant_id)
                    )
                except discord.NotFound:
                    decisions.pop(message_key, None)
                    _save()

                    await interaction.followup.send(
                        "Заявитель больше не состоит на сервере. "
                        "Заявка не была одобрена.",
                        ephemeral=True,
                    )
                    return
                except discord.Forbidden:
                    decisions.pop(message_key, None)
                    _save()

                    await interaction.followup.send(
                        "Бот не может получить данные заявителя.",
                        ephemeral=True,
                    )
                    return
                except discord.HTTPException:
                    decisions.pop(message_key, None)
                    _save()

                    logger.exception(
                        "Не удалось получить заявителя %s",
                        applicant_id,
                    )

                    await interaction.followup.send(
                        "Не удалось получить участника сервера. "
                        "Попробуй позже.",
                        ephemeral=True,
                    )
                    return

                if member.bot:
                    decisions.pop(message_key, None)
                    _save()

                    await interaction.followup.send(
                        "Нельзя оформить отпуск для бота.",
                        ephemeral=True,
                    )
                    return

                if _check_blacklist(applicant_id):
                    decisions.pop(message_key, None)
                    _save()

                    await interaction.followup.send(
                        "Заявитель находится в чёрном списке. "
                        "Одобрение запрещено.",
                        ephemeral=True,
                    )
                    return

                try:
                    saved_name = _get_saved_name(applicant_id)
                    name = saved_name or _clean_name(member)
                except Exception:
                    decisions.pop(message_key, None)
                    _save()

                    logger.exception(
                        "Не удалось получить имя заявителя %s",
                        applicant_id,
                    )

                    await interaction.followup.send(
                        "Не удалось получить кадровые данные заявителя.",
                        ephemeral=True,
                    )
                    return

                nickname = f"Отпуск | {name}"[:32]

                try:
                    edit_result = await _batch_edit(
                        member,
                        nick=nickname,
                        reason=f"Одобрение отпуска: {interaction.user}",
                    )
                    success = _batch_edit_success(edit_result)
                except Exception:
                    logger.exception(
                        "Не удалось установить ник при одобрении отпуска %s",
                        applicant_id,
                    )
                    success = False

                if not success:
                    decisions.pop(message_key, None)
                    _save()

                    await interaction.followup.send(
                        "Не удалось изменить ник участника. "
                        "Проверь иерархию ролей и права бота. "
                        "Заявка оставлена без решения.",
                        ephemeral=True,
                    )
                    return

            try:
                result = await _mark_decided(
                    interaction,
                    emoji,
                )
            except Exception:
                logger.exception(
                    "Не удалось завершить запрос отпуска %s",
                    message_id,
                )

                # Оставляем processing в хранилище:
                # действие с ником могло уже выполниться.
                await interaction.followup.send(
                    "Не удалось обновить сообщение с решением. "
                    "Заявка заблокирована от повторной обработки; "
                    "проверь её вручную.",
                    ephemeral=True,
                )
                return

            if result is False:
                await interaction.followup.send(
                    "Не удалось завершить обработку запроса. "
                    "Заявка заблокирована от повторной обработки; "
                    "проверь её вручную.",
                    ephemeral=True,
                )
                return

            decisions[message_key]["status"] = (
                "approved" if emoji == "✅" else "denied"
            )
            decisions[message_key]["decided_at"] = time.time()

            requests = _get_requests()
            request_record = requests.get(str(applicant_id))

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
                logger.critical(
                    "Не удалось сохранить итоговое решение по отпуску %s.",
                    message_id,
                )

            audit_ok = await _send_vacation_audit(
                interaction,
                applicant_id,
                "approved" if emoji == "✅" else "denied",
                message,
            )
            if not audit_ok:
                logger.error(
                    "Решение по отпуску %s применено, но аудит не подтверждён.",
                    message_id,
                )

            _decided_messages.add(message_id)

            await interaction.followup.send(
                success_text,
                ephemeral=True,
            )

    @discord.ui.button(
        label="Одобрить",
        style=discord.ButtonStyle.success,
        emoji="✅",
        custom_id="vac_approve",
    )
    async def approve(self, interaction, _):
        await self._finish_decision(
            interaction,
            "✅",
            "Отпуск одобрен.",
        )

    @discord.ui.button(
        label="Отказать",
        style=discord.ButtonStyle.danger,
        emoji="❌",
        custom_id="vac_deny",
    )
    async def deny(self, interaction, _):
        await self._finish_decision(
            interaction,
            "❌",
            "Запрос на отпуск отклонён.",
        )
