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
_current_rank = None
_now_date = None
_post_panel = None
_dismissal_panel_embed = None
_staff_check = None
_parse_footer = None
_get_field = None
_blacklist_ranks = None
_batch_edit = None
_audit_send = None
_add_to_blacklist = None
_blacklist_send = None
_mark_decided = None
_msk = None

_data = None
_save_data = None

_decision_locks = {}
_submission_locks = {}
_decided_messages = set()
_last_submission = {}

_SUBMISSION_COOLDOWN = 60
_PENDING_TIMEOUT = 86400

_PROTECTED_ROLE_IDS = {
    1579965755875790962,  # Штаб
    1579965779955417149,  # Военная полиция
    1579965782119416049,  # Отдел кадров
    1579965886113255525,  # Руководитель структуры
}

_ORGANIZATION_ROLE_IDS = {
    # Звания
    1579970726499328061, 1579970723542335588, 1579970717246689291,
    1579970644668579880, 1579970487390576730, 1579967749529018478,
    1579965914957226175, 1579965913078304960, 1579965910784016527,
    1579965909684986047, 1579965907894141090, 1579965906493378760,
    1579965905079763095, 1579965903162843296, 1579965900243869826,
    1579965898448699463, 1579965895856488589, 1579965893570723911,
    1579965891788148926,
    # Общие кадровые роли
    1579965759399010314, 1579965803493728410, 1579965806119485702,
    1579965775924695160, 1579965889476960307,
    # Дополнительные роли
    1579965854567899177, 1579965857780604969, 1579965887455166474,
    # Подразделения
    1579965783411396671, 1579965784724087005, 1579965785814736936,
    1579965786792001610, 1579965789375827999, 1579965790139056153,
}


def configure_dismissal(
    get_saved_name, clean_name, get_static, current_rank, now_date,
    post_panel, dismissal_panel_embed, staff_check, parse_footer,
    get_field, blacklist_ranks, batch_edit, audit_send, add_to_blacklist,
    blacklist_send, mark_decided, msk, data=None, save_data=None,
):
    global _get_saved_name, _clean_name, _get_static, _current_rank, _now_date
    global _post_panel, _dismissal_panel_embed, _staff_check, _parse_footer
    global _get_field, _blacklist_ranks, _batch_edit, _audit_send
    global _add_to_blacklist, _blacklist_send, _mark_decided, _msk
    global _data, _save_data

    _get_saved_name, _clean_name, _get_static = get_saved_name, clean_name, get_static
    _current_rank, _now_date = current_rank, now_date
    _post_panel, _dismissal_panel_embed = post_panel, dismissal_panel_embed
    _staff_check, _parse_footer, _get_field = staff_check, parse_footer, get_field
    _blacklist_ranks, _batch_edit, _audit_send = blacklist_ranks, batch_edit, audit_send
    _add_to_blacklist, _blacklist_send = add_to_blacklist, blacklist_send
    _mark_decided, _msk = mark_decided, msk
    _data, _save_data = data, save_data


def _storage_ready():
    return isinstance(_data, dict) and callable(_save_data)


def _save():
    if not _storage_ready():
        logger.error("Хранилище увольнений не подключено.")
        return False
    try:
        _save_data(_data)
        return True
    except Exception:
        logger.exception("Не удалось сохранить данные увольнений.")
        return False


def _storage_section(key):
    if not _storage_ready():
        return None
    section = _data.get(key)
    if not isinstance(section, dict):
        section = {}
        _data[key] = section
        if not _save():
            return None
    return section


def _get_requests():
    return _storage_section("dismissal_requests")


def _get_decisions():
    return _storage_section("dismissal_decisions")


def _trim_locks(lock_map, limit=500, target=400):
    if len(lock_map) <= limit:
        return
    for key, lock in list(lock_map.items()):
        if not lock.locked():
            lock_map.pop(key, None)
        if len(lock_map) <= target:
            break


def _get_submission_lock(user_id):
    _trim_locks(_submission_locks)
    return _submission_locks.setdefault(user_id, asyncio.Lock())


def _get_decision_lock(message_id):
    _trim_locks(_decision_locks)
    return _decision_locks.setdefault(message_id, asyncio.Lock())


def _reserve_request(user_id):
    requests = _get_requests()
    if requests is None:
        return False, "Хранилище заявок недоступно."

    now = time.time()
    key = str(user_id)
    current = requests.get(key)
    if isinstance(current, dict):
        status = current.get("status")
        try:
            created_at = float(current.get("created_at", 0))
        except (TypeError, ValueError):
            created_at = 0

        if status in ("pending", "processing") and now - created_at < _PENDING_TIMEOUT:
            return False, "У тебя уже есть рапорт на увольнение на рассмотрении."
        if status == "approved":
            return False, "Твой рапорт на увольнение уже одобрен."
        if status in ("pending", "processing"):
            requests.pop(key, None)

    last = _last_submission.get(user_id, 0)
    if now - last < _SUBMISSION_COOLDOWN:
        remaining = max(1, int(_SUBMISSION_COOLDOWN - (now - last)))
        return False, f"Подожди {remaining} сек. перед повторной отправкой."

    requests[key] = {"status": "pending", "created_at": now, "message_id": None}
    if not _save():
        requests.pop(key, None)
        return False, "Не удалось сохранить рапорт. Попробуй позже."
    _last_submission[user_id] = now
    return True, None


def _release_failed_request(user_id):
    requests = _get_requests()
    if requests is None:
        return
    key = str(user_id)
    current = requests.get(key)
    if isinstance(current, dict) and current.get("status") == "pending":
        requests.pop(key, None)
        _save()


def _is_decided(message):
    if message.id in _decided_messages:
        return True
    decisions = _get_decisions()
    record = decisions.get(str(message.id)) if decisions is not None else None
    if isinstance(record, dict) and record.get("status") in ("approved", "denied"):
        return True
    if not message.embeds:
        return False
    if "Рассмотрел -" in (message.embeds[0].description or ""):
        return True
    return not bool(message.components)


def _organization_roles(member):
    return [
        role for role in member.roles
        if role.id in _ORGANIZATION_ROLE_IDS and not role.is_default() and not role.managed
    ]


def _has_protected_role(member):
    return any(role.id in _PROTECTED_ROLE_IDS for role in member.roles)


def _batch_edit_success(result):
    if isinstance(result, tuple):
        return len(result) >= 2 and bool(result[0]) and bool(result[1])
    return bool(result)


async def _safe_post_panel(channel):
    if not callable(_post_panel):
        logger.error("Функция публикации панели увольнения не настроена.")
        return
    try:
        await _post_panel(channel, "dismissal", _dismissal_panel_embed, DismissalPanelView())
    except Exception:
        logger.exception("Не удалось опубликовать панель увольнения в канале %s",
                         getattr(channel, "id", "unknown"))


class DismissalModal(BaseModal):
    def __init__(self):
        super().__init__(title="Рапорт на увольнение")
        self.reason = ui.TextInput(label="Причина", max_length=100, default="ПСЖ", required=True)
        self.add_item(self.reason)

    async def on_submit(self, interaction):
        if interaction.guild is None or interaction.channel is None:
            await interaction.response.send_message("Рапорт можно отправить только на сервере.", ephemeral=True)
            return
        user = interaction.user
        reason = self.reason.value.strip()
        if not 2 <= len(reason) <= 100:
            await interaction.response.send_message("Укажи причину увольнения длиной от 2 до 100 символов.", ephemeral=True)
            return
        if not _storage_ready():
            await interaction.response.send_message("Система увольнений временно недоступна.", ephemeral=True)
            return
        if not all(callable(func) for func in (_get_saved_name, _clean_name, _get_static, _current_rank, _now_date)):
            await interaction.response.send_message("Система увольнений временно недоступна.", ephemeral=True)
            return

        async with _get_submission_lock(user.id):
            allowed, error = _reserve_request(user.id)
            if not allowed:
                await interaction.response.send_message(error, ephemeral=True)
                return
            try:
                name = _get_saved_name(user.id) or _clean_name(user)
                static = _get_static(user.id) or "Не указан"
                rank = _current_rank(user) or "—"
                date = _now_date()
            except Exception:
                logger.exception("Не удалось получить данные для рапорта участника %s", user.id)
                _release_failed_request(user.id)
                await interaction.response.send_message("Не удалось получить кадровые данные. Обратись в отдел кадров.", ephemeral=True)
                return

            emb = discord.Embed(
                title="🚪 Рапорт на увольнение",
                description=f"Рапорт от {user.mention}",
                color=discord.Color.red(),
                timestamp=datetime.now(timezone.utc),
            )
            emb.set_author(name=user.display_name, icon_url=user.display_avatar.url)
            emb.add_field(name="Имя Фамилия", value=str(name)[:1024] or "—", inline=False)
            emb.add_field(name="Номер паспорта (статик)", value=str(static)[:1024] or "—", inline=False)
            emb.add_field(name="Звание", value=str(rank)[:1024] or "—", inline=False)
            emb.add_field(name="Дата", value=str(date)[:1024] or "—", inline=False)
            emb.add_field(name="Причина", value=reason, inline=False)
            emb.set_footer(text=f"ID заявителя: {user.id} • Тип: УВОЛЬНЕНИЕ")

            await interaction.response.defer(ephemeral=True)
            try:
                sent_message = await interaction.channel.send(
                    content=user.mention, embed=emb, view=DismissalDecideView(),
                    allowed_mentions=discord.AllowedMentions.none(),
                )
            except (discord.Forbidden, discord.HTTPException):
                logger.exception("Не удалось отправить рапорт участника %s", user.id)
                _release_failed_request(user.id)
                await interaction.followup.send(
                    "Бот не смог отправить рапорт. Проверь права канала и попробуй позже.",
                    ephemeral=True,
                )
                return

            requests = _get_requests()
            if requests is not None and isinstance(requests.get(str(user.id)), dict):
                requests[str(user.id)]["message_id"] = sent_message.id
                if not _save():
                    logger.error("Рапорт %s отправлен, но его ID не сохранён.", sent_message.id)

            await interaction.followup.send("Рапорт отправлен на рассмотрение!", ephemeral=True)
            asyncio.create_task(_safe_post_panel(interaction.channel))


class DismissalPanelView(BaseView):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Уволиться", style=discord.ButtonStyle.danger, emoji="🚪", custom_id="dis_request_btn")
    async def request(self, interaction, _):
        await interaction.response.send_modal(DismissalModal())


class DismissalDecideView(BaseView):
    def __init__(self):
        super().__init__(timeout=None)

    async def _common(self, interaction):
        if interaction.guild is None or interaction.message is None:
            await interaction.response.send_message("Не удалось определить сервер или рапорт.", ephemeral=True)
            return None
        if not callable(_staff_check):
            await interaction.response.send_message("Проверка прав временно недоступна.", ephemeral=True)
            return None
        try:
            allowed = await _staff_check(interaction)
        except Exception:
            logger.exception("Ошибка проверки прав при рассмотрении увольнения")
            await interaction.response.send_message("Не удалось проверить права. Попробуй позже.", ephemeral=True)
            return None
        if not allowed:
            await interaction.response.send_message("У тебя нет прав для рассмотрения рапортов.", ephemeral=True)
            return None
        try:
            applicant_id, request_type, _ = _parse_footer(interaction.message)
        except Exception:
            logger.exception("Не удалось разобрать рапорт %s", interaction.message.id)
            applicant_id, request_type = None, None
        if applicant_id is None or request_type != "УВОЛЬНЕНИЕ":
            await interaction.response.send_message("Не удалось определить заявителя или тип рапорта.", ephemeral=True)
            return None
        if applicant_id == interaction.user.id:
            await interaction.response.send_message("Нельзя одобрять или отклонять собственный рапорт.", ephemeral=True)
            return None
        return applicant_id

    async def _fetch_member(self, interaction, user_id):
        try:
            return await interaction.guild.fetch_member(user_id)
        except discord.NotFound:
            await interaction.followup.send("Заявитель больше не состоит на сервере.", ephemeral=True)
        except discord.Forbidden:
            await interaction.followup.send("Бот не может получить данные заявителя.", ephemeral=True)
        except discord.HTTPException:
            logger.exception("Не удалось получить участника %s", user_id)
            await interaction.followup.send("Не удалось получить участника сервера. Попробуй позже.", ephemeral=True)
        return None

    async def _claim(self, message_id, applicant_id, executor_id, status):
        decisions = _get_decisions()
        if decisions is None:
            return False
        decisions[str(message_id)] = {
            "status": status,
            "applicant_id": applicant_id,
            "executor_id": executor_id,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
        return _save()

    async def _reset_processing(self, message_id):
        decisions = _get_decisions()
        if decisions is not None:
            record = decisions.get(str(message_id))
            if isinstance(record, dict) and record.get("status") == "processing":
                decisions.pop(str(message_id), None)
                _save()

    @discord.ui.button(label="Одобрить", style=discord.ButtonStyle.success, emoji="✅", custom_id="dis_approve")
    async def approve(self, interaction, _):
        applicant_id = await self._common(interaction)
        if applicant_id is None:
            return
        message_id = interaction.message.id

        async with _get_decision_lock(message_id):
            if _is_decided(interaction.message):
                await interaction.response.send_message("Этот рапорт уже был обработан.", ephemeral=True)
                return
            if not interaction.message.embeds:
                await interaction.response.send_message("В рапорте отсутствуют данные.", ephemeral=True)
                return

            if not await self._claim(message_id, applicant_id, interaction.user.id, "processing"):
                await interaction.response.send_message("Не удалось зафиксировать обработку рапорта. Повтори позже.", ephemeral=True)
                return
            await interaction.response.defer(ephemeral=True)

            try:
                member = await self._fetch_member(interaction, applicant_id)
                if member is None:
                    await self._reset_processing(message_id)
                    return
                executor = await interaction.guild.fetch_member(interaction.user.id)
                bot_member = interaction.guild.me or interaction.guild.get_member(interaction.client.user.id)

                if member.bot:
                    raise ValueError("Нельзя уволить бота через кадровый рапорт.")
                if _has_protected_role(member):
                    raise ValueError("У заявителя защищённая руководящая или кадровая роль. Обычным рапортом уволить его нельзя.")
                if member.top_role >= executor.top_role:
                    raise ValueError("Нельзя увольнять участника с равной или более высокой ролью относительно твоей.")
                if bot_member is None or member.top_role >= bot_member.top_role:
                    raise ValueError("Бот не может управлять ролями этого участника. Проверь иерархию ролей.")

                rank_now = _current_rank(member)
                reason = _get_field(interaction.message.embeds[0], "Причина") or "—"
                name = _get_saved_name(applicant_id) or _clean_name(member)
                static = _get_static(applicant_id) or "Не указан"
                blacklist = rank_now in (_blacklist_ranks or [])
                remove_roles = _organization_roles(member)
                nickname = (f"Уволен + ЧС | {name}" if blacklist else f"Уволен | {name}")[:32]

                edit_result = await _batch_edit(
                    member, remove=remove_roles, nick=nickname,
                    reason=f"Увольнение: {interaction.user} (ID {interaction.user.id})",
                )
                if not _batch_edit_success(edit_result):
                    raise RuntimeError("Не удалось изменить роли или никнейм. Проверь права и иерархию ролей.")

                blacklist_ok = True
                if blacklist:
                    try:
                        blacklist_ok = _add_to_blacklist(applicant_id) is not False
                    except Exception:
                        blacklist_ok = False
                        logger.exception("Не удалось добавить участника %s в ЧС", applicant_id)

                if not await self._claim(message_id, applicant_id, interaction.user.id, "approved"):
                    logger.critical("Участник %s уволен, но не удалось сохранить финальное решение %s", applicant_id, message_id)

                requests = _get_requests()
                if requests is not None:
                    requests[str(applicant_id)] = {
                        "status": "approved", "message_id": message_id,
                        "created_at": time.time(), "executor_id": interaction.user.id,
                    }
                    _save()

                try:
                    marked = await _mark_decided(interaction, "✅")
                except Exception:
                    marked = False
                    logger.exception("Не удалось отметить рапорт %s как одобренный", message_id)

                _decided_messages.add(message_id)
                extra_fields = [("Тип", "Рапорт (ПСЖ)")]
                if blacklist:
                    extra_fields.append(("Чёрный список", "Добавлен в ЧС" if blacklist_ok else "Не удалось добавить автоматически — нужна ручная проверка"))

                audit_ok = False
                try:
                    audit_ok = await _audit_send(
                        interaction.guild, "УВОЛЬНЕНИЕ", interaction.user, member,
                        f"{interaction.user.mention} уволил {member.mention}",
                        static, reason, extra_fields=extra_fields,
                    )
                except Exception:
                    logger.exception("Не удалось записать увольнение %s в аудит", applicant_id)

                if audit_ok is False:
                    logger.error("Увольнение %s выполнено, но кадровый аудит не подтверждён.", applicant_id)

                if blacklist and blacklist_ok:
                    try:
                        await _blacklist_send(interaction.guild, name, static)
                    except Exception:
                        logger.exception("Не удалось отправить запись в канал ЧС для %s", applicant_id)

                response = f"Участник уволен: {member.mention}"
                if marked is False:
                    response += "\n⚠️ Не удалось обновить сообщение рапорта."
                if not audit_ok:
                    response += "\n⚠️ Не удалось подтвердить запись в кадровом аудите. Проверь журнал вручную."
                if blacklist and not blacklist_ok:
                    response += "\n⚠️ Не удалось автоматически добавить его в чёрный список. Требуется ручная проверка."
                await interaction.followup.send(response, ephemeral=True)

            except ValueError as exc:
                await self._reset_processing(message_id)
                await interaction.followup.send(str(exc), ephemeral=True)
            except Exception:
                logger.exception("Ошибка при одобрении увольнения %s", applicant_id)
                await self._reset_processing(message_id)
                await interaction.followup.send(
                    "Не удалось выполнить увольнение. Рапорт оставлен доступным для повторного рассмотрения.",
                    ephemeral=True,
                )

    @discord.ui.button(label="Отказать", style=discord.ButtonStyle.danger, emoji="❌", custom_id="dis_deny")
    async def deny(self, interaction, _):
        applicant_id = await self._common(interaction)
        if applicant_id is None:
            return
        message_id = interaction.message.id

        async with _get_decision_lock(message_id):
            if _is_decided(interaction.message):
                await interaction.response.send_message("Этот рапорт уже был обработан.", ephemeral=True)
                return
            if not await self._claim(message_id, applicant_id, interaction.user.id, "denied"):
                await interaction.response.send_message("Не удалось сохранить решение. Рапорт не был отклонён.", ephemeral=True)
                return
            await interaction.response.defer(ephemeral=True)

            try:
                result = await _mark_decided(interaction, "❌")
            except Exception:
                result = False
                logger.exception("Не удалось отметить рапорт %s как отклонённый", message_id)

            if result is False:
                decisions = _get_decisions()
                if decisions is not None:
                    decisions.pop(str(message_id), None)
                    _save()
                await interaction.followup.send("Не удалось обновить сообщение рапорта. Проверь права бота.", ephemeral=True)
                return

            _decided_messages.add(message_id)
            requests = _get_requests()
            if requests is not None:
                requests[str(applicant_id)] = {
                    "status": "denied", "message_id": message_id,
                    "created_at": time.time(), "executor_id": interaction.user.id,
                }
                _save()

            await interaction.followup.send("Рапорт отклонён.", ephemeral=True)
