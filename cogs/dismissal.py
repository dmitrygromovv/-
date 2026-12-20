
import asyncio
import logging
from datetime import datetime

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

_decision_locks = {}
_decided_messages = set()


# Роли, которые нельзя снимать при обычном увольнении.
_PROTECTED_ROLE_IDS = {
    1579965755875790962,  # Штаб
    1579965779955417149,  # Военная полиция
    1579965782119416049,  # Отдел кадров
    1579965886113255525,  # Руководитель структуры
}


# Только организационные роли, которые снимаются при увольнении.
# Используются ID, а не названия, чтобы переименование роли
# не нарушило работу увольнения.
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
    1579965759399010314,  # Дисциплинарные взыскания
    1579965803493728410,  # Военнослужащий
    1579965806119485702,  # Должность
    1579965775924695160,  # Подразделение
    1579965889476960307,  # Звание

    # Дополнительные роли
    1579965854567899177,  # Гости
    1579965857780604969,  # Доступ к поставкам
    1579965887455166474,  # Государственный сотрудник

    # Подразделения
    1579965783411396671,  # ССО
    1579965784724087005,  # ОБС
    1579965785814736936,  # Учебный батальон
    1579965786792001610,  # Медицинская служба
    1579965789375827999,  # Академия УБ
    1579965790139056153,  # Курсант УКМБ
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
):
    global _get_saved_name, _clean_name, _get_static
    global _current_rank, _now_date
    global _post_panel, _dismissal_panel_embed
    global _staff_check, _parse_footer, _get_field
    global _blacklist_ranks, _batch_edit, _audit_send
    global _add_to_blacklist, _blacklist_send
    global _mark_decided, _msk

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


def _get_decision_lock(message_id):
    lock = _decision_locks.get(message_id)

    if lock is None:
        lock = asyncio.Lock()
        _decision_locks[message_id] = lock

    return lock


def _is_decided(message):
    if message.id in _decided_messages:
        return True

    if not message.embeds:
        return False

    description = message.embeds[0].description or ""

    if "Рассмотрел -" in description:
        return True

    # После обработки кнопки удаляются общей функцией mark_decided.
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


async def _safe_post_panel(channel):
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

        if len(reason) < 2:
            await interaction.response.send_message(
                "Укажи причину увольнения.",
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
            timestamp=datetime.now(_msk),
        )

        emb.set_author(
            name=user.display_name,
            icon_url=user.display_avatar.url,
        )

        emb.add_field(
            name="Имя Фамилия",
            value=str(name)[:1024],
            inline=False,
        )

        emb.add_field(
            name="Номер паспорта (статик)",
            value=str(static)[:1024],
            inline=False,
        )

        emb.add_field(
            name="Звание",
            value=str(rank)[:1024],
            inline=False,
        )

        emb.add_field(
            name="Дата",
            value=str(date)[:1024],
            inline=False,
        )

        emb.add_field(
            name="Причина",
            value=reason[:1024],
            inline=False,
        )

        emb.set_footer(
            text=f"ID заявителя: {user.id} • Тип: УВОЛЬНЕНИЕ"
        )

        await interaction.response.defer(ephemeral=True)

        try:
            await interaction.channel.send(
                content=user.mention,
                embed=emb,
                view=DismissalDecideView(),
            )
        except discord.Forbidden:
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
            await interaction.followup.send(
                "Не удалось отправить рапорт. Попробуй позже.",
                ephemeral=True,
            )
            return

        await interaction.followup.send(
            "Рапорт отправлен на рассмотрение!",
            ephemeral=True,
        )

        asyncio.create_task(
            _safe_post_panel(interaction.channel)
        )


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
        if (
            interaction.guild is None
            or interaction.message is None
        ):
            await interaction.response.send_message(
                "Не удалось определить сервер или рапорт.",
                ephemeral=True,
            )
            return None

        try:
            allowed = await _staff_check(interaction)
        except Exception:
            logger.exception(
                "Ошибка проверки прав при рассмотрении увольнения"
            )

            if not interaction.response.is_done():
                await interaction.response.send_message(
                    "Не удалось проверить права. Попробуй позже.",
                    ephemeral=True,
                )
            return None

        if not allowed:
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

        if (
            applicant_id is None
            or request_type != "УВОЛЬНЕНИЕ"
        ):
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

        message = interaction.message
        message_id = message.id

        async with _get_decision_lock(message_id):
            if _is_decided(message):
                await interaction.response.send_message(
                    "Этот рапорт уже был обработан.",
                    ephemeral=True,
                )
                return

            if not message.embeds:
                await interaction.response.send_message(
                    "В рапорте отсутствуют данные.",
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
                    "Не удалось получить участника сервера. Попробуй позже.",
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

            bot_member = interaction.guild.me

            if (
                bot_member is None
                or member.top_role >= bot_member.top_role
            ):
                await interaction.followup.send(
                    "Бот не может управлять ролями этого участника: "
                    "проверь иерархию ролей.",
                    ephemeral=True,
                )
                return

            rank_now = _current_rank(member)

            reason = (
                _get_field(message.embeds[0], "Причина")
                or "—"
            )

            blacklist = rank_now in (_blacklist_ranks or [])

            remove_roles = _organization_roles(member)

            try:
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

            nickname = (
                f"Уволен + ЧС | {name}"
                if blacklist
                else f"Уволен | {name}"
            )[:32]

            try:
                success = await _batch_edit(
                    member,
                    remove=remove_roles,
                    nick=nickname,
                    reason=f"Увольнение: {interaction.user}",
                )
            except (discord.Forbidden, discord.HTTPException):
                logger.exception(
                    "Ошибка изменения участника при увольнении %s",
                    applicant_id,
                )
                success = False
            except Exception:
                logger.exception(
                    "Неожиданная ошибка при увольнении %s",
                    applicant_id,
                )
                success = False

            if not success:
                await interaction.followup.send(
                    "Не удалось выполнить увольнение. "
                    "Проверь права бота и иерархию ролей. "
                    "Рапорт оставлен без решения.",
                    ephemeral=True,
                )
                return

            # Изменения участника уже выполнены. Блокируем повторное
            # действие в текущем сеансе даже при ошибке дальнейших шагов.
            _decided_messages.add(message_id)

            blacklist_ok = True

            if blacklist:
                try:
                    _add_to_blacklist(applicant_id)
                except Exception:
                    blacklist_ok = False
                    logger.exception(
                        "Не удалось добавить участника %s в чёрный список",
                        applicant_id,
                    )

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
                    "обновить. Повторное действие заблокировано "
                    "в текущем сеансе. Проверь сообщение вручную.",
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
                            "Занесён на 14 дней за непрохождение академии"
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

        message = interaction.message
        message_id = message.id

        async with _get_decision_lock(message_id):
            if _is_decided(message):
                await interaction.response.send_message(
                    "Этот рапорт уже был обработан.",
                    ephemeral=True,
                )
                return

            await interaction.response.defer(ephemeral=True)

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

            await interaction.followup.send(
                "Рапорт отклонён.",
                ephemeral=True,
            )
