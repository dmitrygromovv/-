
import asyncio
import discord
from discord import ui
from datetime import datetime

from cogs.base import BaseView, BaseModal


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
):
    global _get_saved_name, _clean_name, _get_static
    global _post_panel, _vacation_panel_embed
    global _staff_check, _parse_footer, _batch_edit
    global _mark_decided, _msk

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


class VacationModal(BaseModal):
    def __init__(self):
        super().__init__(title="Запрос отпуска")
        self.add_item(
            ui.TextInput(
                label="На какое время отпуск",
                max_length=64,
                placeholder="с 01.01.2026 до 01.02.2026",
            )
        )
        self.add_item(
            ui.TextInput(
                label="Причина",
                style=discord.TextStyle.paragraph,
                max_length=200,
            )
        )

    async def on_submit(self, interaction):
        user = interaction.user

        emb = discord.Embed(
            title="🏖 Запрос отпуска",
            description=f"Запрос отпуска от {user.mention}",
            color=discord.Color.gold(),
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
            name="Статик",
            value=_get_static(user.id),
            inline=False,
        )
        emb.add_field(
            name="Отпуск",
            value=self.children[0].value,
            inline=False,
        )
        emb.add_field(
            name="Причина",
            value=self.children[1].value,
            inline=False,
        )
        emb.set_footer(
            text=f"ID заявителя: {user.id} • Тип: ОТПУСК"
        )

        await interaction.response.send_message(
            "Запрос отправлен!",
            ephemeral=True,
        )

        await interaction.channel.send(
            f"{user.mention}",
            embed=emb,
            view=VacationDecideView(),
        )

        asyncio.create_task(
            _post_panel(
                interaction.channel,
                "vacation",
                _vacation_panel_embed,
                VacationPanelView(),
            )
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
        if not await _staff_check(interaction):
            return False

        applicant_id, _, _ = _parse_footer(interaction.message)

        if applicant_id is None:
            await interaction.response.send_message(
                "Не удалось разобрать запрос.",
                ephemeral=True,
            )
            return False

        return True

    @discord.ui.button(
        label="Одобрить",
        style=discord.ButtonStyle.success,
        emoji="✅",
        custom_id="vac_approve",
    )
    async def approve(self, interaction, _):
        if not await self._common(interaction):
            return

        applicant_id, _, _ = _parse_footer(interaction.message)

        member = (
            interaction.guild.get_member(applicant_id)
            or await interaction.guild.fetch_member(applicant_id)
        )

        name = _get_saved_name(applicant_id) or _clean_name(member)

        await _batch_edit(member, nick=f"Отпуск | {name}")
        await _mark_decided(interaction, "✅")

        await interaction.response.send_message(
            f"Отпуск одобрен: {member.mention}",
            ephemeral=True,
        )

    @discord.ui.button(
        label="Отказать",
        style=discord.ButtonStyle.danger,
        emoji="❌",
        custom_id="vac_deny",
    )
    async def deny(self, interaction, _):
        if not await self._common(interaction):
            return

        await _mark_decided(interaction, "❌")

        await interaction.response.send_message(
            "Отпуск отклонён.",
            ephemeral=True,
        )
