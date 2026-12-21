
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
    1579965755875790962,
    1579965779955417149,
    1579965782119416049,
    1579965886113255525,
}

_ORGANIZATION_ROLE_IDS = {
    # Звания
    1579970726499328061,
    1579970723542335588,
    1579970717246689291,
    1579970644668579880,
    1579970487390576730,
    1579967749529018478,
    1579965914957226175,
    1579965913078304960,
    1579965910784016527,
    1579965909684986047,
    1579965907894141090,
    1579965906493378760,
    1579965905079763095,
    1579965903162843296,
    1579965900243869826,
    1579965898448699463,
    1579965895856488589,
    1579965893570723911,
    1579965891788148926,

    # Общие кадровые роли
    1579965759399010314,
    1579965803493728410,
    1579965806119485702,
    1579965775924695160,
    1579965889476960307,

    # Дополнительные роли
    1579965854567899177,
    1579965857780604969,
    1579965887455166474,

    # Подразделения
    1579965783411396671,
    1579965784724087005,
    1579965785814736936,
    1579965786792001610,
    1579965789375827999,
    1579965790139056153,
}


def configure_dismissal(
    get_saved_name,
    clean_name,
    get_static,
    current_rank,
    now_date,
    post_panel,
    dismissal_panel_embed,
    staff_check,
    parse_footer,
    get_field,
    blacklist_ranks,
    batch_edit,
    audit_send,
    add_to_blacklist,
    blacklist_send,
    mark_decided,
    msk,
    data=None,
    save_data=None,
):
    global _get_saved_name, _clean_name, _get_static
    global _current_rank, _now_date
    global _post_panel, _dismissal_panel_embed
    global _staff_check, _parse_footer, _get_field
    global _blacklist_ranks, _batch_edit, _audit_send
    global _add_to_blacklist, _blacklist_send
    global _mark_decided, _msk
    global _data, _save_data

    _get_saved_name = get_saved_name
    _clean_name = clean_name
    _get_static = get_static
    _current_rank = current_rank
    _now_date = now_date
    _post_panel = post_panel
    _dismissal_panel_embed = dismissal_panel_embed
    _staff_check = staff_check
    _parse_footer = parse_footer
    _get_field = get_field
    _blacklist_ranks = blacklist_ranks
    _batch_edit = batch_edit
    _audit_send = audit_send
    _add_to_blacklist = add_to_blacklist
    _blacklist_send = blacklist_send
    _mark_decided = mark_decided
    _msk = msk

    _data = data
    _save_data = save_data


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


def _get_requests():
    if not _storage_ready():
        return None

    requests = _data.setdefault("dismissal_requests", {})

    if not isinstance(requests, dict):
        requests = {}
        _data["dismissal_requests"] = requests

    return requests


def _get_decisions():
    if not _storage_ready():
        return None

    decisions = _data.setdefault("dismissal_decisions", {})

    if not isinstance(decisions, dict):
        decisions = {}
        _data["dismissal_decisions"] = decisions

    return decisions


def _get_submission_lock(user_id):
    if len(_submission_locks) > 500:
        for old_id, old_lock in list(_submission_locks.items()):
            if not old_lock.locked():
                _submission_locks.pop(old_id, None)

            if len(_submission_locks) <= 400:
                break

    lock = _submission_locks.get(user_id)

    if lock is None:
        lock = asyncio.Lock()
        _submission_locks[user_id] = lock

    return lock


def _get_decision_lock(message_id):
    if len(_decision_locks) > 500:
        for old_id, old_lock in list(_decision_locks.items()):
            if not old_lock.locked():
                _decision_locks.pop(old_id, None)

            if len(_decision_locks) <= 400:
                break

    lock = _decision_locks.get(message_id)

    if lock is None:
        lock = asyncio.Lock()
        _decision_locks[message_id] = lock

    return lock


def _reserve_request(user_id):
    requests = _get_requests()

    if requests is None:
        return False, "Хранилище заявок недоступно."

    now = time.time()
    key = str(user_id)
    current = requests.get(key)

    if isinstance(current, dict):
        status = current.get("status")
        created_at = current.get("created_at", 0)

        if status in ("pending", "processing"):
            if now - created_at < _PENDING_TIMEOUT:
                return False, "У тебя уже есть рапорт на увольнение на рассмотрении."

            requests.pop(key, None)

        elif status == "approved":
            return False, "Твой рапорт на увольнение уже одобрен."

    last = _last_submission.get(user_id, 0)

    if now - last < _SUBMISSION_COOLDOWN:
        remaining = int(_SUBMISSION_COOLDOWN - (now - last))
        return False, f"Подожди {remaining} сек. перед повторной отправкой."

    requests[key] = {
        "status": "pending",
        "created_at": now,
        "message_id": None,
    }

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

    if decisions is not None and str(message.id) in decisions:
        return True

    if not message.embeds:
        return False

    description = message.embeds[0].description or ""

    if "Рассмотрел -" in description:
        return True

    if not message.components:
        return True

    return False


def _organization_roles(member):
    return [
        role
        for role in member.roles
        if (
            role.id in _ORGANIZATION_ROLE_IDS
            and not role.is_default()
            and not role.managed
        )
    ]


def _has_protected_role(member):
    return any(
        role.id in _PROTECTED_ROLE_IDS
        for role in member.roles
    )


def _batch_edit_success(result):
    if isinstance(result, tuple):
        return (
            len(result) >= 2
            and bool(result[0])
            and bool(result[1])
        )

    return bool(result)


async def _safe_post_panel(channel):
    if not callable(_post_panel):
        logger.error("Функция публикации панели увольнения не настроена.")
        return

    try:
        await _post_panel(
            channel,
            "dismissal",
            _dismissal_panel_embed,
            DismissalPanelView(),
        )
    except Exception:
        logger.exception(
            "Не удалось опубликовать панель увольнения в канале %s",
            getattr(channel, "id", "unknown"),
        )


class DismissalModal(BaseModal):
    def __init__(self):
        super().__init__(title="Рапорт на увольнение")

        self.reason = ui.TextInput(
            label="Причина",
            max_length=100,
            default="ПСЖ",
            required=True,
        )

        self.add_item(self.reason)

    async def on_submit(self, interaction):
        if interaction.guild is None or interaction.channel is None:
            await interaction.response.send_message(
                "Рапорт можно отправить только на сервере.",
                ephemeral=True,
            )
            return

        user = interaction.user
        reason = self.reason.value.strip()

        if not 2 <= len(reason) <= 100:
            await interaction.response.send_message(
                "Укажи причину увольнения длиной от 2 до 100 символов.",
                ephemeral=True,
            )
            return

        if not _storage_ready():
            await interaction.response.send_message(
                "Система увольнений временно недоступна.",
                ephemeral=True,
            )
            return

        if not all(callable(func) for func in (
            _get_saved_name,
            _clean_name,
            _get_static,
            _current_rank,
            _now_date,
        )):
            await interaction.response.send_message(
                "Система увольнений временно недоступна.",
                ephemeral=True,
            )
            return

        async with _get_submission_lock(user.id):
            allowed, error = _reserve_request(user.id)

            if not allowed:
                await interaction.response.send_message(
                    error,
                    ephemeral=True,
                )
                return

            try:
                name = _get_saved_name(user.id) or _clean_name(user)
                static = _get_static(user.id) or "Не указан"
                rank = _current_rank(user) or "—"
                date = _now_date()
            except Exception:
                logger.exception(
                    "Не удалось получить данные для рапорта участника %s",
                    user.id,
                )
                _release_failed_request(user.id)

                await interaction.response.send_message(
                    "Не удалось получить кадровые данные. "
                    "Обратись в отдел кадров.",
                    ephemeral=True,
                )
                return

            emb = discord.Embed(
                title="🚪 Рапорт на увольнение",
                description=f"Рапорт от {user.mention}",
                color=discord.Color.red(),
                timestamp=datetime.now(timezone.utc),
            )

            emb.set_author(
                name=user.display_name,
                icon_url=user.display_avatar.url,
            )

            emb.add_field(
                name="Имя Фамилия",
                value=str(name)[:1024] or "—",
                inline=False,
            )

            emb.add_field(
                name="Номер паспорта (статик)",
                value=str(static)[:1024] or "—",
                inline=False,
            )

            emb.add_field(
                name="Звание",
                value=str(rank)[:1024] or "—",
                inline=False,
            )

            emb.add_field(
                name="Дата",
                value=str(date)[:1024] or "—",
                inline=False,
            )

            emb.add_field(
                name="Причина",
                value=reason,
                inline=False,
            )

            emb.set_footer(
                text=f"ID заявителя: {user.id} • Тип: УВОЛЬНЕНИЕ"
            )

            await interaction.response.defer(ephemeral=True)

            try:
                sent_message = await interaction.channel.send(
                    content=user.mention,
                    embed=emb,
                    view=DismissalDecideView(),
                    allowed_mentions=discord.AllowedMentions.none(),
                )
            except discord.Forbidden:
                _release_failed_request(user.id)

                await interaction.followup.send(
                    "Бот не может отправить рапорт. "
                    "Проверь права на отправку сообщений и встраивание ссылок.",
                    ephemeral=True,
                )
                return
            except discord.HTTPException:
                logger.exception(
                    "Не удалось отправить рапорт участника %s",
                    user.id,
                )
                _release_failed_request(user.id)

                await interaction.followup.send(
                    "Не удалось отправить рапорт. Попробуй позже.",
                    ephemeral=True,
                )
                return

            requests = _get_requests()
            requests[str(user.id)]["message_id"] = sent_message.id

            if not _save():
                logger.error(
                    "Рапорт %s отправлен, но его ID не сохранён.",
                    sent_message.id,
                )

            await interaction.followup.send(
                "Рапорт отправлен на рассмотрение!",
                ephemeral=True,
            )

            asyncio.create_task(_safe_post_panel(interaction.channel))


class DismissalPanelView(BaseView):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label="Уволиться",
        style=discord.ButtonStyle.danger,
        emoji="🚪",
        custom_id="dis_request_btn",
    )
    async def request(self, interaction, _):
        await interaction.response.send_modal(DismissalModal())


class DismissalDecideView(BaseView):
    def __init__(self):
        super().__init__(timeout=None)

    async def _common(self, interaction):
        if interaction.guild is None or interaction.message is None:
            await interaction.response.send_message(
                "Не удалось определить сервер или рапорт.",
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
                "Ошибка проверки прав при рассмотрении увольнения"
            )
            await interaction.response.send_message(
                "Не удалось проверить права. Попробуй позже.",
                ephemeral=True,
            )
            return None

        if not allowed:
            await interaction.response.send_message(
                "У тебя нет прав для рассмотрения рапортов.",
                ephemeral=True,
            )
            return None

        try:
            applicant_id, request_type, _ = _parse_footer(
                interaction.message
            )
        except Exception:
            logger.exception(
                "Не удалось разобрать рапорт %s",
                interaction.message.id,
            )
            applicant_id = None
            request_type = None

        if applicant_id is None or request_type != "УВОЛЬНЕНИЕ":
            await interaction.response.send_message(
                "Не удалось определить заявителя или тип рапорта.",
                ephemeral=True,
            )
            return None

        if applicant_id == interaction.user.id:
            await interaction.response.send_message(
                "Нельзя одобрять или отклонять собственный рапорт.",
                ephemeral=True,
            )
            return None

        return applicant_id

    async def _fetch_member(self, interaction, applicant_id):
        try:
            member = (
                interaction.guild.get_member(applicant_id)
                or await interaction.guild.fetch_member(applicant_id)
            )
            return member
        except discord.NotFound:
            await interaction.followup.send(
                "Заявитель больше не состоит на сервере.",
                ephemeral=True,
            )
        except discord.Forbidden:
            await interaction.followup.send(
                "Бот не может получить данные заявителя.",
                ephemeral=True,
            )
        except discord.HTTPException:
            logger.exception(
                "Не удалось получить участника %s",
                applicant_id,
            )
            await interaction.followup.send(
                "Не удалось получить участника сервера. Попробуй позже.",
                ephemeral=True,
            )

        return None

    @discord.ui.button(
        label="Одобрить",
        style=discord.ButtonStyle.success,
        emoji="✅",
        custom_id="dis_approve",
    )
    async def approve(self, interaction, _):
        applicant_id = await self._common(interaction)

        if applicant_id is None:
            return

        message_id = interaction.message.id

        async with _get_decision_lock(message_id):
            if _is_decided(interaction.message):
                await interaction.response.send_message(
                    "Этот рапорт уже был обработан.",
                    ephemeral=True,
                )
                return

            if not interaction.message.embeds:
                await interaction.response.send_message(
                    "В рапорте отсутствуют данные.",
                    ephemeral=True,
                )
                return

            await interaction.response.defer(ephemeral=True)

            member = await self._fetch_member(
                interaction,
                applicant_id,
            )

            if member is None:
                return

            if member.bot:
                await interaction.followup.send(
                    "Нельзя уволить бота через кадровый рапорт.",
                    ephemeral=True,
                )
                return

            executor = interaction.guild.get_member(interaction.user.id)

            if executor is None:
                await interaction.followup.send(
                    "Не удалось проверить твои права на сервере.",
                    ephemeral=True,
                )
                return

            if _has_protected_role(member):
                await interaction.followup.send(
                    "У заявителя есть защищённая руководящая или "
                    "кадровая роль. Обычным рапортом уволить его нельзя.",
                    ephemeral=True,
                )
                return

            if member.top_role >= executor.top_role:
                await interaction.followup.send(
                    "Нельзя увольнять участника с равной или более высокой "
                    "ролью относительно твоей.",
                    ephemeral=True,
                )
                return

            bot_member = interaction.guild.me

            if bot_member is None or member.top_role >= bot_member.top_role:
                await interaction.followup.send(
                    "Бот не может управлять ролями этого участника. "
                    "Проверь иерархию ролей.",
                    ephemeral=True,
                )
                return

            try:
                rank_now = _current_rank(member)
                reason = _get_field(
                    interaction.message.embeds[0],
                    "Причина",
                ) or "—"

                name = (
                    _get_saved_name(applicant_id)
                    or _clean_name(member)
                )

                static = _get_static(applicant_id) or "Не указан"
            except Exception:
                logger.exception(
                    "Не удалось получить кадровые данные %s",
                    applicant_id,
                )
                await interaction.followup.send(
                    "Не удалось получить кадровые данные заявителя. "
                    "Увольнение отменено.",
                    ephemeral=True,
                )
                return

            blacklist = rank_now in (_blacklist_ranks or [])
            remove_roles = _organization_roles(member)

            nickname = (
                f"Уволен + ЧС | {name}"
                if blacklist
                else f"Уволен | {name}"
            )[:32]

            try:
                edit_result = await _batch_edit(
                    member,
                    remove=remove_roles,
                    nick=nickname,
                    reason=f"Увольнение: {interaction.user}",
                )

                success = _batch_edit_success(edit_result)

            except Exception:
                logger.exception(
                    "Ошибка изменения участника при увольнении %s",
                    applicant_id,
                )
                success = False

            if not success:
                await interaction.followup.send(
                    "Не удалось полностью выполнить увольнение: "
                    "не все роли или никнейм удалось изменить. "
                    "Проверь права и иерархию ролей. "
                    "Рапорт оставлен без решения.",
                    ephemeral=True,
                )
                return

            _decided_messages.add(message_id)

            blacklist_ok = True

            if blacklist:
                try:
                    result = _add_to_blacklist(applicant_id)
                    blacklist_ok = result is not False
                except Exception:
                    blacklist_ok = False
                    logger.exception(
                        "Не удалось добавить участника %s в ЧС",
                        applicant_id,
                    )

            decisions = _get_decisions()

            if decisions is not None:
                decisions[str(message_id)] = {
                    "status": "approved",
                    "applicant_id": applicant_id,
                    "executor_id": interaction.user.id,
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                }
                _save()

            requests = _get_requests()

            if requests is not None:
                requests[str(applicant_id)] = {
                    "status": "approved",
                    "message_id": message_id,
                    "created_at": time.time(),
                }
                _save()

            try:
                result = await _mark_decided(
                    interaction,
                    "✅",
                )
            except Exception:
                logger.exception(
                    "Не удалось отметить рапорт %s как одобренный",
                    message_id,
                )
                await interaction.followup.send(
                    "Участник уволен, но сообщение рапорта не удалось "
                    "обновить. Повторное действие заблокировано. "
                    "Проверь сообщение вручную.",
                    ephemeral=True,
                )
                return

            if result is False:
                await interaction.followup.send(
                    "Участник уволен, но не удалось завершить "
                    "обновление рапорта. Проверь сообщение вручную.",
                    ephemeral=True,
                )
                return

            extra_fields = [
                ("Тип", "Рапорт (ПСЖ)"),
            ]

            if blacklist:
                extra_fields.append(
                    (
                        "Чёрный список",
                        (
                            "Добавлен в ЧС"
                            if blacklist_ok
                            else "Не удалось добавить автоматически — нужна ручная проверка"
                        ),
                    )
                )

            try:
                await _audit_send(
                    interaction.guild,
                    "УВОЛЬНЕНИЕ",
                    interaction.user,
                    member,
                    f"{interaction.user.mention} уволил {member.mention}",
                    static,
                    reason,
                    extra_fields=extra_fields,
                )
            except Exception:
                logger.exception(
                    "Не удалось записать увольнение %s в аудит",
                    applicant_id,
                )

            if blacklist and blacklist_ok:
                try:
                    await _blacklist_send(
                        interaction.guild,
                        name,
                        static,
                    )
                except Exception:
                    logger.exception(
                        "Не удалось отправить запись в канал ЧС для %s",
                        applicant_id,
                    )

            result_text = f"Участник уволен: {member.mention}"

            if blacklist and not blacklist_ok:
                result_text += (
                    "\n⚠️ Не удалось автоматически добавить его "
                    "в чёрный список. Требуется ручная проверка."
                )

            await interaction.followup.send(
                result_text,
                ephemeral=True,
            )

    @discord.ui.button(
        label="Отказать",
        style=discord.ButtonStyle.danger,
        emoji="❌",
        custom_id="dis_deny",
    )
    async def deny(self, interaction, _):
        applicant_id = await self._common(interaction)

        if applicant_id is None:
            return

        message_id = interaction.message.id

        async with _get_decision_lock(message_id):
            if _is_decided(interaction.message):
                await interaction.response.send_message(
                    "Этот рапорт уже был обработан.",
                    ephemeral=True,
                )
                return

            await interaction.response.defer(ephemeral=True)

            decisions = _get_decisions()

            if decisions is not None:
                decisions[str(message_id)] = {
                    "status": "denied",
                    "applicant_id": applicant_id,
                    "executor_id": interaction.user.id,
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                }

                if not _save():
                    await interaction.followup.send(
                        "Не удалось сохранить решение. "
                        "Рапорт не был отклонён.",
                        ephemeral=True,
                    )
                    return

            try:
                result = await _mark_decided(
                    interaction,
                    "❌",
                )
            except Exception:
                logger.exception(
                    "Не удалось отметить рапорт %s как отклонённый",
                    message_id,
                )
                await interaction.followup.send(
                    "Не удалось обновить сообщение рапорта. "
                    "Проверь права бота.",
                    ephemeral=True,
                )
                return

            if result is False:
                await interaction.followup.send(
                    "Не удалось завершить обработку рапорта.",
                    ephemeral=True,
                )
                return

            _decided_messages.add(message_id)

            requests = _get_requests()

            if requests is not None:
                requests[str(applicant_id)] = {
                    "status": "denied",
                    "message_id": message_id,
                    "created_at": time.time(),
                }
                _save()

            await interaction.followup.send(
                "Рапорт отклонён.",
                ephemeral=True,
            )
