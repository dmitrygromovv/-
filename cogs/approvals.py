
import asyncio
import logging
import re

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
_blacklist_checker = None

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
    is_blacklisted=None,
):
    global _data, _save_data, _has_staff, _get_field
    global _find_role, _batch_edit, _now_date, _audit_send
    global _blacklist_checker

    _data = data
    _save_data = save_data
    _has_staff = has_staff
    _get_field = get_field
    _find_role = find_role
    _batch_edit = batch_edit
    _now_date = now_date
    _audit_send = audit_send
    _blacklist_checker = is_blacklisted


def _get_lock(message_id):
    message_id = str(message_id)

    # Удаляем только свободные блокировки, не затрагивая активные операции.
    if len(_decision_locks) > 300:
        for key, lock in list(_decision_locks.items()):
            if not lock.locked() and key != message_id:
                _decision_locks.pop(key, None)
            if len(_decision_locks) <= 200:
                break

    if message_id not in _decision_locks:
        _decision_locks[message_id] = asyncio.Lock()

    return _decision_locks[message_id]


def _storage_section(name):
    if not isinstance(_data, dict):
        raise RuntimeError("Хранилище данных не настроено.")

    section = _data.get(name)
    if not isinstance(section, dict):
        logger.warning("Раздел %s отсутствует или повреждён; создан заново.", name)
        section = {}
        _data[name] = section
        _save_data(_data)
    return section


def _get_decisions():
    return _storage_section("application_decisions")


def _get_pending_applications():
    return _storage_section("pending_applications")


def _reset_processing(message_id):
    """Разрешает повторную попытку, если одобрение не завершилось."""
    decisions = _get_decisions()
    key = str(message_id)
    current = decisions.get(key)
    if isinstance(current, dict) and current.get("status") == "processing":
        decisions.pop(key, None)
        _save_data(_data)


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

    key = str(message_id)

    decisions[key] = {
        "status": status,
        "moderator_id": str(moderator_id),
        "applicant_id": str(applicant_id),
        "type": app_type,
        "date": _now_date(),
    }

    # Удаляем ожидающую заявку только после окончательного решения.
    if status in ("approved", "denied"):
        pending = _get_pending_applications()
        applicant_key = str(applicant_id)
        entry = pending.get(applicant_key)

        if isinstance(entry, dict):
            pending_message_id = entry.get("message_id")

            if str(pending_message_id) == key:
                pending.pop(applicant_key, None)

    _save_data(_data)


def _is_blacklisted(user_id):
    if not callable(_blacklist_checker):
        logger.error(
            "Проверка ЧС не подключена к approvals.py."
        )
        return True

    try:
        return bool(_blacklist_checker(user_id))

    except Exception:
        logger.exception(
            "Не удалось проверить ЧС пользователя %s.",
            user_id,
        )
        return True


def _is_protected_target(member):
    if member.guild_permissions.administrator:
        return True

    try:
        # Защита по постоянному ID роли Штаба, без поиска по подстроке имени.
        staff_role_id = 1579965755875790962
        if any(role.id == staff_role_id for role in member.roles):
            return True

    except Exception:
        logger.exception(
            "Не удалось проверить защищённые роли участника %s.",
            member.id,
        )
        return True

    return False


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

        if not callable(_has_staff):
            logger.error("Проверка прав Штаба не настроена.")

            await interaction.response.send_message(
                "Система проверки прав временно недоступна.",
                ephemeral=True,
            )
            return False

        try:
            allowed = _has_staff(interaction)
        except Exception:
            logger.exception(
                "Ошибка проверки прав пользователя %s.",
                interaction.user.id,
            )
            allowed = False

        if not allowed:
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

        # Проверяем ЧС непосредственно перед выдачей ролей.
        if _is_blacklisted(applicant_id):
            return False, (
                "Заявитель находится в чёрном списке. "
                "Выдача ролей запрещена."
            )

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
            return False, (
                "Не удалось получить данные заявителя. Попробуй позже."
            )

        if member.bot:
            return False, "Нельзя одобрить заявку от имени бота."

        if _is_protected_target(member):
            return False, (
                "Нельзя изменять роли администратора или сотрудника Штаба."
            )

        moderator = interaction.user

        if member.id == moderator.id:
            return False, "Нельзя одобрять собственную заявку."

        if member.top_role >= moderator.top_role:
            return False, (
                "Нельзя одобрить заявку участника с равной "
                "или более высокой ролью."
            )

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
                nick=str(nick)[:32],
                reason=f"Одобрено {moderator}",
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
            statics = _storage_section("statics")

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

            join_dates = _storage_section("join_dates")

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

        # Фиксируем одобрение каждого типа заявки, а не только ВС РФ/УКМБ.
        audit_category = {
            "ВС РФ": "ТРУДОУСТРОЙСТВО",
            "УКМБ": "ТРУДОУСТРОЙСТВО",
            "ДОСТУП К ПОСТАВКАМ": "ДОСТУП К ПОСТАВКАМ",
            "ГОС СОТРУДНИК": "ГОСУДАРСТВЕННЫЙ СОТРУДНИК",
        }.get(app_type, "ОДОБРЕНИЕ ЗАЯВКИ")
        try:
            audit_ok = await _audit_send(
                    guild,
                    audit_category,
                    moderator,
                    member,
                    (
                        f"{moderator.mention} "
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
                    "Не удалось отправить аудит одобрения заявки участника %s.",
                    applicant_id,
                )

        except Exception:
            logger.exception(
                "Ошибка аудита одобрения заявки участника %s.",
                applicant_id,
            )

        return True, f"Заявка одобрена: {member.mention}"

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

        message_id = str(message.id)

        async with _get_lock(message_id):
            decisions = _get_decisions()
            existing = decisions.get(message_id)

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

                try:
                    _reset_processing(message_id)
                except Exception:
                    logger.exception(
                        "Не удалось сбросить processing заявки %s.", message_id
                    )
                await interaction.followup.send(
                    "Произошла ошибка при обработке. Если роли не были выданы, "
                    "заявку можно попробовать обработать повторно.",
                    ephemeral=True,
                )
                return

            if not success:
                try:
                    _reset_processing(message_id)
                except Exception:
                    logger.exception(
                        "Не удалось сбросить processing заявки %s.", message_id
                    )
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

        message_id = str(message.id)

        async with _get_lock(message_id):
            decisions = _get_decisions()
            existing = decisions.get(message_id)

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
