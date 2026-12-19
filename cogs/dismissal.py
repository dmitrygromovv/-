
import asyncio
import discord
from discord import ui
from datetime import datetime

from cogs.base import BaseView, BaseModal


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


class DismissalModal(BaseModal):
    def __init__(self):
        super().__init__(title="Рапорт на увольнение")
        self.reason = ui.TextInput(
            label="Причина",
            max_length=100,
            default="ПСЖ",
        )
        self.add_item(self.reason)

    async def on_submit(self, interaction):
        user = interaction.user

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
            value=_get_saved_name(user.id) or _clean_name(user),
            inline=False,
        )
        emb.add_field(
            name="Номер паспорта (статик)",
            value=_get_static(user.id),
            inline=False,
        )
        emb.add_field(
            name="Звание",
            value=_current_rank(user) or "—",
            inline=False,
        )
        emb.add_field(
            name="Дата",
            value=_now_date(),
            inline=False,
        )
        emb.add_field(
            name="Причина",
            value=self.reason.value,
            inline=False,
        )
        emb.set_footer(
            text=f"ID заявителя: {user.id} • Тип: УВОЛЬНЕНИЕ"
        )

        await interaction.response.send_message(
            "Рапорт отправлен!",
            ephemeral=True,
        )

        await interaction.channel.send(
            f"{user.mention}",
            embed=emb,
            view=DismissalDecideView(),
        )

        asyncio.create_task(
            _post_panel(
                interaction.channel,
                "dismissal",
                _dismissal_panel_embed,
                DismissalPanelView(),
            )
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
        if not await _staff_check(interaction):
            return False

        applicant_id, _, _ = _parse_footer(interaction.message)

        if applicant_id is None:
            await interaction.response.send_message(
                "Не удалось разобрать рапорт.",
                ephemeral=True,
            )
            return False

        return True

    @discord.ui.button(
        label="Одобрить",
        style=discord.ButtonStyle.success,
        emoji="✅",
        custom_id="dis_approve",
    )
    async def approve(self, interaction, _):
        if not await self._common(interaction):
            return

        applicant_id, _, emb = _parse_footer(interaction.message)

        member = (
            interaction.guild.get_member(applicant_id)
            or await interaction.guild.fetch_member(applicant_id)
        )

        rank_now = _current_rank(member)
        reason = _get_field(emb, "Причина") or "—"
        blacklist = rank_now in _blacklist_ranks

        remove = [
            r for r in member.roles
            if not r.managed and r != interaction.guild.default_role
        ]

        name = _get_saved_name(applicant_id) or _clean_name(member)
        nick = (
            f"Уволен + ЧС | {name}"
            if blacklist
            else f"Уволен | {name}"
        )

        await _batch_edit(
            member,
            remove=remove,
            nick=nick,
            reason=f"Увольнение: {interaction.user}",
        )

        asyncio.create_task(
            _audit_send(
                interaction.guild,
                "УВОЛЬНЕНИЕ",
                interaction.user,
                member,
                f"{interaction.user.mention} уволил {member.mention}",
                _get_static(applicant_id),
                reason,
                extra_fields=[
                    ("Тип", "Рапорт (ПСЖ)")
                ] + (
                    [(
                        "Чёрный список",
                        "Занесён на 14 дней за непрохождение академии",
                    )]
                    if blacklist else []
                ),
            )
        )

        if blacklist:
            _add_to_blacklist(applicant_id)
            asyncio.create_task(
                _blacklist_send(
                    interaction.guild,
                    name,
                    _get_static(applicant_id),
                )
            )

        await _mark_decided(interaction, "✅")

        await interaction.response.send_message(
            f"Уволен: {member.mention}",
            ephemeral=True,
        )

    @discord.ui.button(
        label="Отказать",
        style=discord.ButtonStyle.danger,
        emoji="❌",
        custom_id="dis_deny",
    )
    async def deny(self, interaction, _):
        if not await self._common(interaction):
            return

        await _mark_decided(interaction, "❌")

        await interaction.response.send_message(
            "Рапорт отклонён.",
            ephemeral=True,
        )
