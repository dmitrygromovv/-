
import asyncio
import re
import discord
from discord import ui

from cogs.base import BaseView, BaseModal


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


class ReasonModal(BaseModal):
    def __init__(self, title, callback):
        super().__init__(title=title)
        self.reason = ui.TextInput(
            label="Причина",
            style=discord.TextStyle.paragraph,
            max_length=200,
        )
        self.add_item(self.reason)
        self.callback = callback

    async def on_submit(self, interaction):
        await self.callback(interaction, self.reason.value)


def _quick_select(options, callback):
    view = BaseView(timeout=120)

    async def pick(interaction):
        await callback(interaction)

    sel = ui.Select(
        placeholder="Выбери вариант...",
        options=options,
    )
    sel.callback = pick
    view.add_item(sel)

    return view


class EditCaseModal(BaseModal):
    def __init__(self, member, member_id):
        super().__init__(title="Редактирование дела")

        self.member_id = member_id
        saved = _data["statics"].get(str(member_id), {})

        self.name_in = ui.TextInput(
            label="Имя Фамилия",
            max_length=64,
            default=saved.get("name") or _clean_name(member),
        )

        self.static_in = ui.TextInput(
            label="Номер паспорта (статик)",
            max_length=32,
            default=saved.get("static") or "",
        )

        self.add_item(self.name_in)
        self.add_item(self.static_in)

    async def on_submit(self, interaction):
        rec = _data["statics"].setdefault(str(self.member_id), {})
        rec["name"] = self.name_in.value
        rec["static"] = self.static_in.value

        _save_data(_data)

        emb = interaction.message.embeds[0]

        for f in emb.fields:
            if f.name == "Фамилия Имя":
                f.value = self.name_in.value
            elif f.name == "Статик":
                f.value = self.static_in.value

        await interaction.response.edit_message(embed=emb)
        await interaction.followup.send(
            "Личное дело обновлено ✅",
            ephemeral=True,
        )


class PersonalCaseView(BaseView):
    def __init__(self):
        super().__init__(timeout=None)

    def _target(self, interaction):
        m = re.search(
            r"ID: (\d+)",
            interaction.message.embeds[0].footer.text,
        )
        return int(m.group(1)) if m else None

    async def _guard(self, interaction):
        if not _has_staff(interaction):
            await interaction.response.send_message(
                "Доступно только Штабу бригады.",
                ephemeral=True,
            )
            return None

        tid = self._target(interaction)

        if tid is None:
            await interaction.response.send_message(
                "Не удалось определить участника.",
                ephemeral=True,
            )
            return None

        member = interaction.guild.get_member(tid)

        if member is None:
            try:
                member = await interaction.guild.fetch_member(tid)
            except discord.NotFound:
                await interaction.response.send_message(
                    "Участник больше не находится на сервере.",
                    ephemeral=True,
                )
                return None
            except discord.HTTPException:
                await interaction.response.send_message(
                    "Не удалось получить данные участника. Попробуй позже.",
                    ephemeral=True,
                )
                return None

        return member

    def _rank_options(self, idx, direction):
        if direction == "up":
            options = _ranks[:idx]
        else:
            options = _ranks[idx + 1:] if idx is not None else _ranks

        return [
            discord.SelectOption(label=r, value=r)
            for r in options
        ] or [
            discord.SelectOption(
                label="Нет доступных званий",
                value="-",
            )
        ]

    @discord.ui.button(
        label="Повысить",
        style=discord.ButtonStyle.success,
        custom_id="ld_promote",
    )
    async def promote(self, interaction, _):
        member = await self._guard(interaction)

        if not member:
            return

        idx = _current_rank_idx(member)

        if idx is None:
            idx = len(_ranks) - 1

        options = self._rank_options(idx, "up")

        async def on_pick(sel_interaction):
            rank = sel_interaction.data["values"][0]

            if rank == "-":
                return

            async def apply(inter, reason):
                try:
                    await _set_rank(
                        member,
                        rank,
                        f"Повышение: {inter.user}",
                    )
                except RuntimeError as e:
                    return await inter.response.send_message(
                        str(e),
                        ephemeral=True,
                    )

                await inter.response.send_message(
                    f"{member.mention} повышен до «{rank}».",
                    ephemeral=True,
                )

                asyncio.create_task(
                    _audit_send(
                        interaction.guild,
                        "ПОВЫШЕНИЕ",
                        inter.user,
                        member,
                        f"{inter.user.mention} повысил {member.mention} до звания **{rank}**",
                        _get_static(member.id),
                        reason,
                    )
                )

            await sel_interaction.response.send_modal(
                ReasonModal("Причина повышения", apply)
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

        if not member:
            return

        idx = _current_rank_idx(member)
        options = self._rank_options(idx, "down")

        async def on_pick(sel_interaction):
            rank = sel_interaction.data["values"][0]

            if rank == "-":
                return

            async def apply(inter, reason):
                try:
                    await _set_rank(
                        member,
                        rank,
                        f"Понижение: {inter.user}",
                    )
                except RuntimeError as e:
                    return await inter.response.send_message(
                        str(e),
                        ephemeral=True,
                    )

                await inter.response.send_message(
                    f"{member.mention} понижен до «{rank}».",
                    ephemeral=True,
                )

                asyncio.create_task(
                    _audit_send(
                        interaction.guild,
                        "ПОНИЖЕНИЕ",
                        inter.user,
                        member,
                        f"{inter.user.mention} понизил {member.mention} до звания **{rank}**",
                        _get_static(member.id),
                        reason,
                    )
                )

            await sel_interaction.response.send_modal(
                ReasonModal("Причина понижения", apply)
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

        if not member:
            return

        async def apply(inter, reason):
            rank_now = _current_rank(member)

            remove = [
                r for r in member.roles
                if not r.managed and r != interaction.guild.default_role
            ]

            name = _get_saved_name(member.id) or _clean_name(member)

            if rank_now in _blacklist_ranks:
                nick = f"Уволен + ЧС | {name}"
            else:
                nick = f"Уволен | {name}"

            await _batch_edit(
                member,
                remove=remove,
                nick=nick,
                reason=f"Увольнение: {inter.user}",
            )

            await inter.response.send_message(
                f"{member.mention} уволен.",
                ephemeral=True,
            )

            asyncio.create_task(
                _audit_send(
                    interaction.guild,
                    "УВОЛЬНЕНИЕ",
                    inter.user,
                    member,
                    f"{inter.user.mention} уволил {member.mention}",
                    _get_static(member.id),
                    reason,
                    extra_fields=[
                        ("Тип", "Личное дело")
                    ] + (
                        [(
                            "Чёрный список",
                            "Занесён на 14 дней за непрохождение академии",
                        )]
                        if rank_now in _blacklist_ranks
                        else []
                    ),
                )
            )

            if rank_now in _blacklist_ranks:
                _add_to_blacklist(member.id)

                asyncio.create_task(
                    _blacklist_send(
                        interaction.guild,
                        name,
                        _get_static(member.id),
                    )
                )

        await interaction.response.send_modal(
            ReasonModal("Причина увольнения", apply)
        )

    @discord.ui.button(
        label="Подразделение",
        style=discord.ButtonStyle.primary,
        custom_id="ld_unit",
    )
    async def unit(self, interaction, _):
        member = await self._guard(interaction)

        if not member:
            return

        options = [
            discord.SelectOption(label=r.name, value=key)
            for key in _units
            for r in [_find_role(interaction.guild, key)]
            if r
        ]

        async def on_pick(sel_interaction):
            unit_key = sel_interaction.data["values"][0]
            new_role = _find_role(interaction.guild, unit_key)
            old_role = _current_unit_role(member)

            async def apply(inter, reason):
                remove = (
                    [old_role]
                    if old_role and old_role in member.roles
                    else []
                )

                await _batch_edit(
                    member,
                    add=[new_role],
                    remove=remove,
                    nick=_unit_nick(member, unit_key),
                    reason=f"Подразделение: {inter.user}",
                )

                await inter.response.send_message(
                    f"{member.mention} → {new_role.name}",
                    ephemeral=True,
                )

                asyncio.create_task(
                    _audit_send(
                        interaction.guild,
                        "ПОДРАЗДЕЛЕНИЕ",
                        inter.user,
                        member,
                        f"{inter.user.mention} принял {member.mention} в подразделение **{new_role.name}**",
                        _get_static(member.id),
                        reason,
                        extra_fields=[
                            ("Префикс ника", f"`{_units[unit_key]}`")
                        ],
                    )
                )

            await sel_interaction.response.send_modal(
                ReasonModal("Причина перевода", apply)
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

        if not member:
            return

        await interaction.response.send_modal(
            EditCaseModal(member, member.id)
        )

    @discord.ui.button(
        label="Скрыть",
        style=discord.ButtonStyle.grey,
        emoji="❌",
        custom_id="ld_hide",
    )
    async def hide(self, interaction, _):
        await interaction.response.edit_message(
            content="❎ Личное дело закрыто.",
            embed=None,
            view=None,
        )


async def personal_case_impl(
    interaction: discord.Interaction,
    member: discord.Member,
):
    join_date = _data["join_dates"].get(str(member.id))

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
    emb.set_thumbnail(url=member.display_avatar.url)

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
    value=unit if unit else "—",
    inline=False,
)

    emb.set_footer(text=f"ID: {member.id}")

    await interaction.response.send_message(
        embed=emb,
        view=PersonalCaseView(),
        ephemeral=True,
    )
