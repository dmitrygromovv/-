
import asyncio
import logging
import re

import discord
from discord import ui

from cogs.base import BaseView, BaseModal


logger = logging.getLogger("rmrp_bot")

_data = None
_save_data = None
_clean_name = None
_has_staff = None
_ranks = None
_current_rank_idx = None
_set_rank = None
_audit_send = None
_get_static = None
_current_rank = None
_blacklist_ranks = None
_get_saved_name = None
_batch_edit = None
_add_to_blacklist = None
_blacklist_send = None
_find_role = None
_units = None
_current_unit_role = None
_unit_nick = None

_action_locks = {}


def configure_personnel(
    data,
    save_data,
    clean_name,
    has_staff,
    ranks,
    current_rank_idx,
    set_rank,
    audit_send,
    get_static,
    current_rank,
    blacklist_ranks,
    get_saved_name,
    batch_edit,
    add_to_blacklist,
    blacklist_send,
    find_role,
    units,
    current_unit_role,
    unit_nick,
):
    global _data, _save_data, _clean_name, _has_staff
    global _ranks, _current_rank_idx, _set_rank, _audit_send
    global _get_static, _current_rank, _blacklist_ranks
    global _get_saved_name, _batch_edit, _add_to_blacklist
    global _blacklist_send, _find_role, _units
    global _current_unit_role, _unit_nick

    _data = data
    _save_data = save_data
    _clean_name = clean_name
    _has_staff = has_staff
    _ranks = ranks
    _current_rank_idx = current_rank_idx
    _set_rank = set_rank
    _audit_send = audit_send
    _get_static = get_static
    _current_rank = current_rank
    _blacklist_ranks = blacklist_ranks
    _get_saved_name = get_saved_name
    _batch_edit = batch_edit
    _add_to_blacklist = add_to_blacklist
    _blacklist_send = blacklist_send
    _find_role = find_role
    _units = units
    _current_unit_role = current_unit_role
    _unit_nick = unit_nick


def _get_lock(member_id):
    member_id = int(member_id)

    # Удаляем свободные блокировки, чтобы словарь не рос бесконечно.
    if len(_action_locks) > 300:
        for old_id, old_lock in list(_action_locks.items()):
            if not old_lock.locked():
                _action_locks.pop(old_id, None)
            if len(_action_locks) <= 200:
                break

    lock = _action_locks.get(member_id)
    if lock is None:
        lock = asyncio.Lock()
        _action_locks[member_id] = lock
    return lock


async def _audit(*args, **kwargs):
    if not callable(_audit_send):
        logger.error("Функция кадрового аудита не настроена.")
        return False

    try:
        result = await _audit_send(*args, **kwargs)

        if result is False:
            logger.error("Кадровый аудит не подтвердил отправку.")

        return result is not False

    except Exception:
        logger.exception("Ошибка отправки кадрового аудита.")
        return False


async def _blacklist_log(*args, **kwargs):
    if not callable(_blacklist_send):
        logger.error("Функция аудита ЧС не настроена.")
        return False

    try:
        result = await _blacklist_send(*args, **kwargs)
        return result is not False

    except Exception:
        logger.exception("Ошибка отправки аудита ЧС.")
        return False


def _organization_roles(guild):
    """Возвращает только известные организационные роли."""

    names = {
        "дисциплинарные взыскания",
        "подразделение",
        "академия уб",
        "курсант укмб",
        "военнослужащий",
        "должность",
        "звание",
        "гости",
        "доступ к поставкам",
        "государственный сотрудник",
        "руководитель структуры",
    }

    names.update(_ranks or [])
    names.update((_units or {}).keys())

    result = set()

    for name in names:
        role = _find_role(guild, name)

        if role is not None:
            result.add(role.id)

    return result


def _has_staff_for_member(member):
    if member is None or member.guild is None:
        return False

    # Точный ID роли «Штаб» из конфигурации сервера.
    staff_role_id = 1579965755875790962
    return any(role.id == staff_role_id for role in member.roles)


async def _check_target(interaction, member):
    if interaction.guild is None:
        await interaction.response.send_message(
            "Эта операция доступна только на сервере.",
            ephemeral=True,
        )
        return False

    if not _has_staff(interaction):
        await interaction.response.send_message(
            "Доступно только Штабу бригады.",
            ephemeral=True,
        )
        return False

    if member.id == interaction.user.id:
        await interaction.response.send_message(
            "Нельзя выполнять кадровые действия в отношении себя.",
            ephemeral=True,
        )
        return False

    if member.bot:
        await interaction.response.send_message(
            "Нельзя выполнять кадровые действия в отношении ботов.",
            ephemeral=True,
        )
        return False

    if member.guild_permissions.administrator:
        await interaction.response.send_message(
            "Нельзя выполнять кадровые действия в отношении администратора.",
            ephemeral=True,
        )
        return False

    if _has_staff_for_member(member):
        await interaction.response.send_message(
            "Нельзя выполнять кадровые действия в отношении сотрудника Штаба.",
            ephemeral=True,
        )
        return False

    bot_member = interaction.guild.me

    if bot_member is None:
        await interaction.response.send_message(
            "Не удалось определить участника-бота.",
            ephemeral=True,
        )
        return False

    if member.top_role >= bot_member.top_role:
        await interaction.response.send_message(
            "Роль участника находится выше или на одном уровне "
            "с ролью бота. Перемести роль бота выше.",
            ephemeral=True,
        )
        return False

    if member.top_role >= interaction.user.top_role:
        await interaction.response.send_message(
            "Нельзя выполнять кадровые действия в отношении участника "
            "с равной или более высокой ролью.",
            ephemeral=True,
        )
        return False

    return True


def _storage_section(name):
    """Возвращает корректный словарь раздела, восстанавливая повреждённый тип."""
    if not isinstance(_data, dict):
        logger.error("Основное хранилище кадровых данных недоступно.")
        return None

    section = _data.get(name)
    if not isinstance(section, dict):
        logger.warning("Раздел data[%r] повреждён или отсутствует; создан новый.", name)
        section = {}
        _data[name] = section
        try:
            if callable(_save_data):
                _save_data(_data)
        except Exception:
            logger.exception("Не удалось сохранить восстановленный раздел %s.", name)
            return None
    return section


def _valid_name(name):
    name = str(name or "").strip()

    return (
        3 <= len(name) <= 64
        and bool(re.fullmatch(r"[А-Яа-яЁёA-Za-z -]+", name))
    )


def _valid_static(static):
    return bool(re.fullmatch(r"\d{1,32}", str(static or "").strip()))


async def _check_modal_target(interaction, member):
    if interaction.guild is None:
        await interaction.response.send_message(
            "Эта операция доступна только на сервере.",
            ephemeral=True,
        )
        return False

    if not _has_staff(interaction):
        await interaction.response.send_message(
            "У тебя больше нет доступа к кадровым действиям.",
            ephemeral=True,
        )
        return False

    if member.id == interaction.user.id:
        await interaction.response.send_message(
            "Нельзя выполнять кадровые действия в отношении себя.",
            ephemeral=True,
        )
        return False

    if member.bot or member.guild_permissions.administrator:
        await interaction.response.send_message(
            "Кадровые действия в отношении этого участника запрещены.",
            ephemeral=True,
        )
        return False

    if _has_staff_for_member(member):
        await interaction.response.send_message(
            "Нельзя выполнять кадровые действия в отношении сотрудника Штаба.",
            ephemeral=True,
        )
        return False

    bot_member = interaction.guild.me

    if (
        bot_member is None
        or member.top_role >= bot_member.top_role
        or member.top_role >= interaction.user.top_role
    ):
        await interaction.response.send_message(
            "Недостаточно прав или высоты роли для этого действия.",
            ephemeral=True,
        )
        return False

    return True


class ReasonModal(BaseModal):
    def __init__(self, title, callback, member=None):
        super().__init__(title=title)

        self.reason = ui.TextInput(
            label="Причина",
            style=discord.TextStyle.paragraph,
            max_length=200,
            required=True,
        )

        self.add_item(self.reason)
        self.callback = callback
        self.member = member

    async def on_submit(self, interaction):
        if self.member is not None:
            if not await _check_modal_target(interaction, self.member):
                return

        elif not _has_staff(interaction):
            await interaction.response.send_message(
                "У тебя больше нет доступа к кадровым действиям.",
                ephemeral=True,
            )
            return

        reason = self.reason.value.strip()

        if len(reason) < 3:
            await interaction.response.send_message(
                "Причина должна содержать минимум 3 символа.",
                ephemeral=True,
            )
            return

        await self.callback(interaction, reason)


def _quick_select(options, callback):
    view = BaseView(timeout=120)

    select = ui.Select(
        placeholder="Выбери вариант...",
        options=options,
        min_values=1,
        max_values=1,
    )

    select.callback = callback
    view.add_item(select)

    return view


class EditCaseModal(BaseModal):
    def __init__(self, member, member_id, source_message):
        super().__init__(title="Редактирование дела")

        self.member = member
        self.member_id = member_id
        self.source_message = source_message

        statics = _storage_section("statics") or {}
        saved = statics.get(str(member_id), {})

        if not isinstance(saved, dict):
            saved = {}

        self.name_in = ui.TextInput(
            label="Имя Фамилия",
            max_length=64,
            default=saved.get("name") or _clean_name(member),
            required=True,
        )

        self.static_in = ui.TextInput(
            label="Номер паспорта (статик)",
            max_length=32,
            default=saved.get("static") or "",
            required=True,
        )

        self.add_item(self.name_in)
        self.add_item(self.static_in)

    async def on_submit(self, interaction):
        if not await _check_modal_target(interaction, self.member):
            return

        name = self.name_in.value.strip()
        static = self.static_in.value.strip()

        if not _valid_name(name):
            await interaction.response.send_message(
                "Укажи корректные имя и фамилию.",
                ephemeral=True,
            )
            return

        if not _valid_static(static):
            await interaction.response.send_message(
                "Статик должен содержать только цифры.",
                ephemeral=True,
            )
            return

        async with _get_lock(self.member_id):
            statics = _storage_section("statics")
            if statics is None:
                await interaction.response.send_message(
                    "Хранилище личных дел недоступно.",
                    ephemeral=True,
                )
                return

            rec = statics.get(str(self.member_id))
            if rec is None:
                rec = {}
                statics[str(self.member_id)] = rec

            if not isinstance(rec, dict):
                await interaction.response.send_message(
                    "Некорректная запись личного дела.",
                    ephemeral=True,
                )
                return

            old_name = rec.get("name")
            old_static = rec.get("static")

            rec["name"] = name
            rec["static"] = static

            try:
                _save_data(_data)

            except Exception:
                if old_name is None:
                    rec.pop("name", None)
                else:
                    rec["name"] = old_name

                if old_static is None:
                    rec.pop("static", None)
                else:
                    rec["static"] = old_static

                logger.exception(
                    "Не удалось сохранить личное дело участника %s.",
                    self.member_id,
                )

                await interaction.response.send_message(
                    "Не удалось сохранить личное дело.",
                    ephemeral=True,
                )
                return

            if self.source_message and self.source_message.embeds:
                emb = self.source_message.embeds[0]

                for field in emb.fields:
                    if field.name == "Фамилия Имя":
                        field.value = name
                    elif field.name == "Статик":
                        field.value = static

                try:
                    await self.source_message.edit(embed=emb)
                except discord.HTTPException:
                    logger.exception(
                        "Не удалось обновить сообщение личного дела %s.",
                        self.member_id,
                    )

        await interaction.response.send_message(
            "Личное дело обновлено.",
            ephemeral=True,
        )


class PersonalCaseView(BaseView):
    def __init__(self):
        super().__init__(timeout=None)

    def _target(self, interaction):
        if not interaction.message or not interaction.message.embeds:
            return None

        footer = interaction.message.embeds[0].footer.text or ""
        match = re.search(r"ID:\s*(\d+)", footer)

        return int(match.group(1)) if match else None

    async def _guard(self, interaction):
        if interaction.guild is None:
            await interaction.response.send_message(
                "Эта операция доступна только на сервере.",
                ephemeral=True,
            )
            return None

        if not _has_staff(interaction):
            await interaction.response.send_message(
                "Доступно только Штабу бригады.",
                ephemeral=True,
            )
            return None

        target_id = self._target(interaction)

        if target_id is None:
            await interaction.response.send_message(
                "Не удалось определить участника.",
                ephemeral=True,
            )
            return None

        if target_id == interaction.user.id:
            await interaction.response.send_message(
                "Нельзя выполнять кадровые действия в отношении себя.",
                ephemeral=True,
            )
            return None

        member = interaction.guild.get_member(target_id)

        if member is None:
            try:
                member = await interaction.guild.fetch_member(target_id)

            except discord.NotFound:
                await interaction.response.send_message(
                    "Участник больше не находится на сервере.",
                    ephemeral=True,
                )
                return None

            except discord.Forbidden:
                await interaction.response.send_message(
                    "Бот не может получить данные участника.",
                    ephemeral=True,
                )
                return None

            except discord.HTTPException:
                logger.exception(
                    "Ошибка получения участника %s.",
                    target_id,
                )

                await interaction.response.send_message(
                    "Не удалось получить данные участника. Попробуй позже.",
                    ephemeral=True,
                )
                return None

        if not await _check_target(interaction, member):
            return None

        return member

    def _rank_options(self, idx, direction):
        if not _ranks:
            return []

        if idx is None:
            idx = len(_ranks) - 1

        if direction == "up":
            options = _ranks[:idx]
        else:
            options = _ranks[idx + 1:]

        return [
            discord.SelectOption(
                label=rank[:100],
                value=rank,
            )
            for rank in options
        ]

    @discord.ui.button(
        label="Повысить",
        style=discord.ButtonStyle.success,
        custom_id="ld_promote",
    )
    async def promote(self, interaction, _):
        member = await self._guard(interaction)

        if member is None:
            return

        idx = _current_rank_idx(member)
        options = self._rank_options(idx, "up")

        if not options:
            await interaction.response.send_message(
                "У участника уже максимальное звание.",
                ephemeral=True,
            )
            return

        async def on_pick(select_interaction):
            rank = select_interaction.data["values"][0]

            if rank not in _ranks:
                await select_interaction.response.send_message(
                    "Выбрано неизвестное звание.",
                    ephemeral=True,
                )
                return

            async def apply(inter, reason):
                async with _get_lock(member.id):
                    if not await _check_modal_target(inter, member):
                        return

                    current_idx = _current_rank_idx(member)

                    if current_idx is None:
                        await inter.response.send_message(
                            "Не удалось определить текущее звание участника.",
                            ephemeral=True,
                        )
                        return

                    selected_idx = _ranks.index(rank)

                    if selected_idx >= current_idx:
                        await inter.response.send_message(
                            "Звание участника уже изменилось. "
                            "Открой повышение заново.",
                            ephemeral=True,
                        )
                        return

                    try:
                        await _set_rank(
                            member,
                            rank,
                            f"Повышение: {inter.user}",
                        )

                    except Exception:
                        logger.exception(
                            "Не удалось повысить участника %s.",
                            member.id,
                        )

                        await inter.response.send_message(
                            "Не удалось изменить звание. "
                            "Проверь права бота и настройки ролей.",
                            ephemeral=True,
                        )
                        return

                    await inter.response.send_message(
                        f"{member.mention} повышен до «{rank}».",
                        ephemeral=True,
                    )

                    await _audit(
                        inter.guild,
                        "ПОВЫШЕНИЕ",
                        inter.user,
                        member,
                        (
                            f"{inter.user.mention} повысил "
                            f"{member.mention} до звания **{rank}**"
                        ),
                        _get_static(member.id),
                        reason,
                    )

            await select_interaction.response.send_modal(
                ReasonModal(
                    "Причина повышения",
                    apply,
                    member,
                )
            )

        await interaction.response.send_message(
            "Выбери звание:",
            ephemeral=True,
            view=_quick_select(options, on_pick),
        )

    @discord.ui.button(
        label="Понизить",
        style=discord.ButtonStyle.secondary,
        custom_id="ld_demote",
    )
    async def demote(self, interaction, _):
        member = await self._guard(interaction)

        if member is None:
            return

        idx = _current_rank_idx(member)
        options = self._rank_options(idx, "down")

        if not options:
            await interaction.response.send_message(
                "У участника уже минимальное звание.",
                ephemeral=True,
            )
            return

        async def on_pick(select_interaction):
            rank = select_interaction.data["values"][0]

            if rank not in _ranks:
                await select_interaction.response.send_message(
                    "Выбрано неизвестное звание.",
                    ephemeral=True,
                )
                return

            async def apply(inter, reason):
                async with _get_lock(member.id):
                    if not await _check_modal_target(inter, member):
                        return

                    current_idx = _current_rank_idx(member)

                    if current_idx is None:
                        await inter.response.send_message(
                            "Не удалось определить текущее звание участника.",
                            ephemeral=True,
                        )
                        return

                    selected_idx = _ranks.index(rank)

                    if selected_idx <= current_idx:
                        await inter.response.send_message(
                            "Звание участника уже изменилось. "
                            "Открой понижение заново.",
                            ephemeral=True,
                        )
                        return

                    try:
                        await _set_rank(
                            member,
                            rank,
                            f"Понижение: {inter.user}",
                        )

                    except Exception:
                        logger.exception(
                            "Не удалось понизить участника %s.",
                            member.id,
                        )

                        await inter.response.send_message(
                            "Не удалось изменить звание. "
                            "Проверь права бота и настройки ролей.",
                            ephemeral=True,
                        )
                        return

                    await inter.response.send_message(
                        f"{member.mention} понижен до «{rank}».",
                        ephemeral=True,
                    )

                    await _audit(
                        inter.guild,
                        "ПОНИЖЕНИЕ",
                        inter.user,
                        member,
                        (
                            f"{inter.user.mention} понизил "
                            f"{member.mention} до звания **{rank}**"
                        ),
                        _get_static(member.id),
                        reason,
                    )

            await select_interaction.response.send_modal(
                ReasonModal(
                    "Причина понижения",
                    apply,
                    member,
                )
            )

        await interaction.response.send_message(
            "Выбери звание:",
            ephemeral=True,
            view=_quick_select(options, on_pick),
        )

    @discord.ui.button(
        label="Уволить",
        style=discord.ButtonStyle.danger,
        custom_id="ld_fire",
    )
    async def fire(self, interaction, _):
        member = await self._guard(interaction)

        if member is None:
            return

        async def apply(inter, reason):
            async with _get_lock(member.id):
                if not await _check_modal_target(inter, member):
                    return

                rank_now = _current_rank(member)

                name = (
                    _get_saved_name(member.id)
                    or _clean_name(member)
                )

                blacklisted = rank_now in (_blacklist_ranks or [])

                if blacklisted:
                    nick = f"Уволен + ЧС | {name}"
                else:
                    nick = f"Уволен | {name}"

                allowed_ids = _organization_roles(inter.guild)

                remove = [
                    role
                    for role in member.roles
                    if (
                        role.id in allowed_ids
                        and not role.managed
                        and role != inter.guild.default_role
                    )
                ]

                try:
                    ok = await _batch_edit(
                        member,
                        remove=remove,
                        nick=nick[:32],
                        reason=f"Увольнение: {inter.user}",
                    )

                except Exception:
                    logger.exception(
                        "Ошибка увольнения участника %s.",
                        member.id,
                    )
                    ok = False

                if not ok:
                    await inter.response.send_message(
                        "Не удалось уволить участника. "
                        "Проверь права бота и иерархию ролей.",
                        ephemeral=True,
                    )
                    return

                blacklist_saved = True

                if blacklisted:
                    try:
                        result = _add_to_blacklist(member.id)

                        if result is False:
                            blacklist_saved = False

                    except Exception:
                        logger.exception(
                            "Ошибка внесения участника %s в ЧС.",
                            member.id,
                        )
                        blacklist_saved = False

                    if not blacklist_saved:
                        logger.critical(
                            "Участник %s уволен, но запись в ЧС не сохранена.",
                            member.id,
                        )

                extra_fields = [
                    ("Тип", "Личное дело"),
                ]

                if blacklisted:
                    extra_fields.append(
                        (
                            "Чёрный список",
                            (
                                "Занесён за непрохождение академии"
                                if blacklist_saved
                                else "ОШИБКА: не удалось сохранить запись в ЧС"
                            ),
                        )
                    )

                    if blacklist_saved:
                        await _blacklist_log(
                            inter.guild,
                            name,
                            _get_static(member.id),
                        )

                await _audit(
                    inter.guild,
                    "УВОЛЬНЕНИЕ",
                    inter.user,
                    member,
                    f"{inter.user.mention} уволил {member.mention}",
                    _get_static(member.id),
                    reason,
                    extra_fields=extra_fields,
                )

                if blacklisted and not blacklist_saved:
                    await inter.response.send_message(
                        f"{member.mention} уволен, но не удалось внести "
                        "его в ЧС. Необходимо вручную проверить запись "
                        "в хранилище.",
                        ephemeral=True,
                    )
                else:
                    await inter.response.send_message(
                        f"{member.mention} уволен.",
                        ephemeral=True,
                    )

        await interaction.response.send_modal(
            ReasonModal(
                "Причина увольнения",
                apply,
                member,
            )
        )

    @discord.ui.button(
        label="Подразделение",
        style=discord.ButtonStyle.primary,
        custom_id="ld_unit",
    )
    async def unit(self, interaction, _):
        member = await self._guard(interaction)

        if member is None:
            return

        options = []

        for key in _units:
            role = _find_role(interaction.guild, key)

            if role is not None:
                options.append(
                    discord.SelectOption(
                        label=role.name[:100],
                        value=key,
                    )
                )

        if not options:
            await interaction.response.send_message(
                "Не найдены роли подразделений. Проверь настройки в main.py.",
                ephemeral=True,
            )
            return

        async def on_pick(select_interaction):
            unit_key = select_interaction.data["values"][0]

            if unit_key not in _units:
                await select_interaction.response.send_message(
                    "Выбрано неизвестное подразделение.",
                    ephemeral=True,
                )
                return

            new_role = _find_role(
                select_interaction.guild,
                unit_key,
            )

            if new_role is None:
                await select_interaction.response.send_message(
                    "Роль выбранного подразделения не найдена.",
                    ephemeral=True,
                )
                return

            async def apply(inter, reason):
                async with _get_lock(member.id):
                    if not await _check_modal_target(inter, member):
                        return

                    old_unit_key = _current_unit_role(member)

                    old_role = (
                        _find_role(inter.guild, old_unit_key)
                        if old_unit_key
                        else None
                    )

                    remove = (
                        [old_role]
                        if old_role is not None and old_role in member.roles
                        else []
                    )

                    try:
                        ok = await _batch_edit(
                            member,
                            add=[new_role],
                            remove=remove,
                            nick=_unit_nick(member, unit_key)[:32],
                            reason=f"Подразделение: {inter.user}",
                        )

                    except Exception:
                        logger.exception(
                            "Ошибка смены подразделения участника %s.",
                            member.id,
                        )
                        ok = False

                    if not ok:
                        await inter.response.send_message(
                            "Не удалось изменить подразделение. "
                            "Проверь права бота и иерархию ролей.",
                            ephemeral=True,
                        )
                        return

                    await inter.response.send_message(
                        f"{member.mention} → {new_role.name}",
                        ephemeral=True,
                    )

                    await _audit(
                        inter.guild,
                        "ПОДРАЗДЕЛЕНИЕ",
                        inter.user,
                        member,
                        (
                            f"{inter.user.mention} перевёл "
                            f"{member.mention} в подразделение "
                            f"**{new_role.name}**"
                        ),
                        _get_static(member.id),
                        reason,
                        extra_fields=[
                            (
                                "Префикс ника",
                                f"`{_units[unit_key]}`",
                            )
                        ],
                    )

            await select_interaction.response.send_modal(
                ReasonModal(
                    "Причина перевода",
                    apply,
                    member,
                )
            )

        await interaction.response.send_message(
            "Выбери подразделение:",
            ephemeral=True,
            view=_quick_select(options, on_pick),
        )

    @discord.ui.button(
        label="Редактировать",
        style=discord.ButtonStyle.secondary,
        custom_id="ld_edit",
    )
    async def edit_btn(self, interaction, _):
        member = await self._guard(interaction)

        if member is None:
            return

        await interaction.response.send_modal(
            EditCaseModal(
                member,
                member.id,
                interaction.message,
            )
        )

    @discord.ui.button(
        label="Скрыть",
        style=discord.ButtonStyle.grey,
        emoji="❌",
        custom_id="ld_hide",
    )
    async def hide(self, interaction, _):
        if interaction.guild is None or not _has_staff(interaction):
            await interaction.response.send_message(
                "Доступно только Штабу бригады.",
                ephemeral=True,
            )
            return

        await interaction.response.edit_message(
            content="❎ Личное дело закрыто.",
            embed=None,
            view=None,
        )


async def personal_case_impl(
    interaction: discord.Interaction,
    member: discord.Member,
):
    if interaction.guild is None:
        await interaction.response.send_message(
            "Личные дела доступны только на сервере.",
            ephemeral=True,
        )
        return

    if not _has_staff(interaction):
        await interaction.response.send_message(
            "Просматривать личные дела может только Штаб бригады.",
            ephemeral=True,
        )
        return

    if member.guild.id != interaction.guild.id:
        await interaction.response.send_message(
            "Участник не относится к этому серверу.",
            ephemeral=True,
        )
        return

    if member.bot:
        await interaction.response.send_message(
            "Личное дело бота недоступно.",
            ephemeral=True,
        )
        return

    join_dates = _storage_section("join_dates") or {}
    join_date = join_dates.get(str(member.id))

    if not join_date and member.joined_at:
        join_date = member.joined_at.strftime("%d.%m.%Y")

    rank = _current_rank(member)
    unit = _current_unit_role(member)

    emb = discord.Embed(
        title="ЛИЧНОЕ ДЕЛО",
        color=discord.Color.blurple(),
    )

    emb.set_author(
        name=member.display_name,
        icon_url=member.display_avatar.url,
    )

    emb.set_thumbnail(
        url=member.display_avatar.url,
    )

    emb.add_field(
        name="Фамилия Имя",
        value=_get_saved_name(member.id) or _clean_name(member),
        inline=False,
    )

    emb.add_field(
        name="Статик",
        value=_get_static(member.id),
        inline=False,
    )

    emb.add_field(
        name="Дата вступления",
        value=join_date or "—",
        inline=False,
    )

    emb.add_field(
        name="Звание",
        value=rank or "—",
        inline=False,
    )

    emb.add_field(
        name="Подразделение",
        value=unit or "—",
        inline=False,
    )

    emb.set_footer(
        text=f"ID: {member.id}",
    )

    await interaction.response.send_message(
        embed=emb,
        view=PersonalCaseView(),
        ephemeral=True,
    )