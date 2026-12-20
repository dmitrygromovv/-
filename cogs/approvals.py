
import asyncio
import re
import logging

import discord

from cogs.base import BaseView


logger = logging.getLogger("rmrp_bot")

_data = None
_save_data = None
_has_staff = None
_get_field = None
_find_role = None
_batch_edit = None
_now_date = None
_audit_send = None

_decision_locks = {}


def configure_approvals(
    data,
    save_data,
    has_staff,
    get_field,
    find_role,
    batch_edit,
    now_date,
    audit_send,
):
    global _data, _save_data, _has_staff, _get_field
    global _find_role, _batch_edit, _now_date, _audit_send

    _data = data
    _save_data = save_data
    _has_staff = has_staff
    _get_field = get_field
    _find_role = find_role
    _batch_edit = batch_edit
    _now_date = now_date
    _audit_send = audit_send


def _get_lock(message_id):
    if message_id not in _decision_locks:
        _decision_locks[message_id] = asyncio.Lock()

    return _decision_locks[message_id]


def _get_decisions():
    if not isinstance(_data, dict):
        raise RuntimeError("Хранилище данных не настроено.")

    decisions = _data.setdefault("application_decisions", {})

    if not isinstance(decisions, dict):
        raise RuntimeError("Некорректное хранилище решений заявок.")

    return decisions


def _parse_application(message):
    if not message or not message.embeds:
        return None, None, None

    embed = message.embeds[0]

    if not embed.footer or not embed.footer.text:
        return None, None, None

    match = re.search(
        r"ID заявителя:\s*(\d+)\s*•\s*Тип:\s*(.+?)\s*$",
        embed.footer.text,
    )

    if not match:
        return None, None, None

    return (
        int(match.group(1)),
        match.group(2).strip(),
        embed,
    )


def _required_roles(guild, names):
    roles = []

    for name in names:
        role = _find_role(guild, name)

        if role is None:
            return None, name

        roles.append(role)

    return roles, None


def _save_decision(
    message_id,
    status,
    moderator_id,
    applicant_id,
    app_type,
):
    decisions = _get_decisions()

    decisions[str(message_id)] = {
        "status": status,
        "moderator_id": moderator_id,
        "applicant_id": applicant_id,
        "type": app_type,
        "date": _now_date(),
    }

    _save_data(_data)


async def _finish(interaction, mark, text):
    message = interaction.message

    if message is None:
        return False

    try:
        current = await message.channel.fetch_message(message.id)

        if not current.embeds:
            await current.edit(view=None)
            return True

        embed = current.embeds[0]

        embed.color = (
            discord.Color.green()
            if mark == "✅"
            else discord.Color.red()
        )

        description = embed.description or ""

        if text not in description:
            embed.description = f"{description}\n\n{text}"

        await current.edit(
            embed=embed,
            view=None,
        )

        try:
            await current.add_reaction(mark)
        except discord.HTTPException:
            logger.warning(
                "Не удалось добавить реакцию к заявке %s.",
                message.id,
            )

        return True

    except discord.NotFound:
        logger.warning(
            "Сообщение заявки %s не найдено.",
            message.id,
        )
        return False

    except discord.HTTPException:
        logger.exception(
            "Не удалось завершить оформление заявки %s.",
            message.id,
        )
        return False


class ApproveView(BaseView):
    def __init__(self):
        super().__init__(timeout=None)

    async def _check(self, interaction):
        if interaction.guild is None:
            await interaction.response.send_message(
                "Эта кнопка работает только на сервере.",
                ephemeral=True,
            )
            return False

        if not _has_staff(interaction):
            await interaction.response.send_message(
                "Одобрять и отклонять заявки может только Штаб бригады.",
                ephemeral=True,
            )
            return False

        return True

    async def _process_approval(
        self,
        interaction,
        applicant_id,
        app_type,
        embed,
    ):
        guild = interaction.guild

        try:
            member = (
                guild.get_member(applicant_id)
                or await guild.fetch_member(applicant_id)
            )

        except discord.NotFound:
            return False, "Заявитель больше не состоит на сервере."

        except discord.Forbidden:
            return False, (
                "Бот не может получить данные заявителя. "
                "Проверь права бота."
            )

        except discord.HTTPException:
            logger.exception(
                "Ошибка получения участника %s.",
                applicant_id,
            )
            return False, "Не удалось получить данные заявителя. Попробуй позже."

        name = (
            _get_field(embed, "Имя Фамилия")
            or member.display_name
        )

        static = (
            _get_field(embed, "Номер паспорта (статик)")
            or "—"
        )

        if app_type == "УКМБ":
            reason_field = "Прохождение УКМБ"
        else:
            reason_field = (
                _get_field(embed, "Призыв/Электронная заявка")
                or "—"
            )

        org = (
            _get_field(embed, "Организация (сокращенно)")
            or "—"
        )

        if app_type == "ВС РФ":
            role_names = [
                "дисциплинарные взыскания",
                "подразделение",
                "академия уб",
                "военнослужащий",
                "должность",
                "звание",
                "рядовой",
            ]
            nick = f"А | {name}"

        elif app_type == "УКМБ":
            role_names = [
                "дисциплинарные взыскания",
                "подразделение",
                "курсант укмб",
                "военнослужащий",
                "должность",
                "звание",
                "рядовой",
            ]
            nick = f"УКМБ | {name}"

        elif app_type == "ДОСТУП К ПОСТАВКАМ":
            role_names = [
                "гости",
                "доступ к поставкам",
                "государственный сотрудник",
            ]
            nick = f"{org} | {name}"

        elif app_type == "ГОС СОТРУДНИК":
            role_names = [
                "гости",
                "руководитель структуры",
            ]
            nick = f"{org} | {name}"

        else:
            return False, f"Неизвестный тип заявки: {app_type}"

        roles, missing_role = _required_roles(
            guild,
            role_names,
        )

        if missing_role:
            return False, (
                f"Не найдена необходимая роль: **{missing_role}**. "
                "Проверь ID ролей в main.py."
            )

        try:
            success = await _batch_edit(
                member,
                add=roles,
                nick=nick,
                reason=f"Одобрено {interaction.user}",
            )

        except discord.Forbidden:
            success = False

        except discord.HTTPException:
            logger.exception(
                "Ошибка изменения участника %s.",
                applicant_id,
            )
            success = False

        except Exception:
            logger.exception(
                "Неожиданная ошибка изменения участника %s.",
                applicant_id,
            )
            success = False

        if not success:
            return False, (
                "Не удалось выдать роли или изменить ник. "
                "Проверь права бота и иерархию ролей."
            )

        # После успешной выдачи ролей сохраняем личные данные.
        try:
            statics = _data.setdefault("statics", {})

            if not isinstance(statics, dict):
                raise RuntimeError("Некорректный раздел statics.")

            rec = statics.setdefault(
                str(applicant_id),
                {},
            )

            if not isinstance(rec, dict):
                raise RuntimeError("Некорректная запись участника.")

            rec["static"] = str(static)
            rec["name"] = str(name)

            if org != "—":
                rec["org"] = str(org)

            join_dates = _data.setdefault("join_dates", {})

            if not isinstance(join_dates, dict):
                raise RuntimeError("Некорректный раздел join_dates.")

            join_dates.setdefault(
                str(applicant_id),
                _now_date(),
            )

            _save_data(_data)

        except Exception:
            logger.exception(
                "Роли выданы участнику %s, но данные не сохранены.",
                applicant_id,
            )

            return False, (
                "Роли уже выданы, но произошла ошибка сохранения данных. "
                "Заявка оставлена в состоянии обработки. "
                "Проверь хранилище вручную."
            )

        # Кадровый аудит для приёма в ВС РФ и УКМБ.
        if app_type in ("ВС РФ", "УКМБ"):
            try:
                audit_ok = await _audit_send(
                    guild,
                    "ТРУДОУСТРОЙСТВО",
                    interaction.user,
                    member,
                    (
                        f"{interaction.user.mention} "
                        f"принял {member.mention} на службу"
                    ),
                    static,
                    reason_field,
                    extra_fields=[
                        ("Тип заявки", app_type),
                    ],
                )

                if not audit_ok:
                    logger.error(
                        "Не удалось отправить аудит приёма участника %s.",
                        applicant_id,
                    )

            except Exception:
                logger.exception(
                    "Ошибка кадрового аудита участника %s.",
                    applicant_id,
                )

        return True, f"Заявка одобрена: {member.mention}"

    async def _process_denial(self, interaction):
        return True, "Заявка отклонена."

    @discord.ui.button(
        label="Одобрить",
        style=discord.ButtonStyle.success,
        emoji="✅",
        custom_id="app_approve",
    )
    async def approve(self, interaction, _):
        if not await self._check(interaction):
            return

        message = interaction.message

        if message is None:
            await interaction.response.send_message(
                "Не удалось получить сообщение заявки.",
                ephemeral=True,
            )
            return

        message_id = message.id

        async with _get_lock(message_id):
            decisions = _get_decisions()
            existing = decisions.get(str(message_id))

            if existing:
                await interaction.response.send_message(
                    "Эта заявка уже обрабатывалась. "
                    f"Текущий статус: `{existing.get('status', 'неизвестен')}`.",
                    ephemeral=True,
                )
                return

            applicant_id, app_type, embed = _parse_application(message)

            if applicant_id is None:
                await interaction.response.send_message(
                    "Не удалось разобрать заявку.",
                    ephemeral=True,
                )
                return

            if applicant_id == interaction.user.id:
                await interaction.response.send_message(
                    "Нельзя одобрять собственную заявку.",
                    ephemeral=True,
                )
                return

            await interaction.response.defer(ephemeral=True)

            # Сначала фиксируем начало обработки.
            try:
                _save_decision(
                    message_id,
                    "processing",
                    interaction.user.id,
                    applicant_id,
                    app_type,
                )

            except Exception:
                logger.exception(
                    "Не удалось зафиксировать начало обработки заявки %s.",
                    message_id,
                )

                await interaction.followup.send(
                    "Не удалось сохранить состояние заявки. "
                    "Операция отменена.",
                    ephemeral=True,
                )
                return

            try:
                success, result_message = await self._process_approval(
                    interaction,
                    applicant_id,
                    app_type,
                    embed,
                )

            except Exception:
                logger.exception(
                    "Ошибка обработки заявки %s.",
                    message_id,
                )

                await interaction.followup.send(
                    "Произошла ошибка при обработке заявки. "
                    "Статус оставлен как processing для проверки.",
                    ephemeral=True,
                )
                return

            if not success:
                # Не возвращаем заявку в pending автоматически:
                # это исключает повторную выдачу ролей после частичного сбоя.
                await interaction.followup.send(
                    result_message,
                    ephemeral=True,
                )
                return

            try:
                _save_decision(
                    message_id,
                    "approved",
                    interaction.user.id,
                    applicant_id,
                    app_type,
                )

            except Exception:
                logger.exception(
                    "Не удалось сохранить итог одобрения заявки %s.",
                    message_id,
                )

                await interaction.followup.send(
                    "Роли выданы, но итоговый статус не удалось сохранить. "
                    "Проверь хранилище вручную.",
                    ephemeral=True,
                )
                return

            await _finish(
                interaction,
                "✅",
                f"Проверил: {interaction.user.mention}",
            )

            await interaction.followup.send(
                result_message,
                ephemeral=True,
            )

    @discord.ui.button(
        label="Отказать",
        style=discord.ButtonStyle.danger,
        emoji="❌",
        custom_id="app_deny",
    )
    async def deny(self, interaction, _):
        if not await self._check(interaction):
            return

        message = interaction.message

        if message is None:
            await interaction.response.send_message(
                "Не удалось получить сообщение заявки.",
                ephemeral=True,
            )
            return

        message_id = message.id

        async with _get_lock(message_id):
            decisions = _get_decisions()

            existing = decisions.get(str(message_id))

            if existing:
                await interaction.response.send_message(
                    "Эта заявка уже обрабатывалась. "
                    f"Текущий статус: `{existing.get('status', 'неизвестен')}`.",
                    ephemeral=True,
                )
                return

            applicant_id, app_type, _ = _parse_application(message)

            if applicant_id is None:
                await interaction.response.send_message(
                    "Не удалось разобрать заявку.",
                    ephemeral=True,
                )
                return

            if applicant_id == interaction.user.id:
                await interaction.response.send_message(
                    "Нельзя отклонять собственную заявку.",
                    ephemeral=True,
                )
                return

            await interaction.response.defer(ephemeral=True)

            try:
                _save_decision(
                    message_id,
                    "denied",
                    interaction.user.id,
                    applicant_id,
                    app_type,
                )

            except Exception:
                logger.exception(
                    "Не удалось сохранить отказ по заявке %s.",
                    message_id,
                )

                await interaction.followup.send(
                    "Не удалось сохранить решение. Операция отменена.",
                    ephemeral=True,
                )
                return

            await _finish(
                interaction,
                "❌",
                f"Отклонил: {interaction.user.mention}",
            )

            await interaction.followup.send(
                "Заявка отклонена.",
                ephemeral=True,
            )
