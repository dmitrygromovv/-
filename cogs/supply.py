
import asyncio
import discord
from discord import ui
from datetime import datetime

from cogs.base import BaseView


_get_org = None
_post_panel = None
_supply_panel_embed = None
_staff_check = None
_parse_footer = None
_mark_decided = None
_msk = None


def configure_supply(
    get_org,
    post_panel,
    supply_panel_embed,
    staff_check,
    parse_footer,
    mark_decided,
    msk,
):
    global _get_org, _post_panel, _supply_panel_embed
    global _staff_check, _parse_footer, _mark_decided, _msk

    _get_org = get_org
    _post_panel = post_panel
    _supply_panel_embed = supply_panel_embed
    _staff_check = staff_check
    _parse_footer = parse_footer
    _mark_decided = mark_decided
    _msk = msk


def _quick_select(options, callback):
    class SelectView(BaseView):
        def __init__(self):
            super().__init__(timeout=120)
            self.add_item(Select())

    class Select(ui.Select):
        def __init__(self):
            super().__init__(
                placeholder="Выбери вариант",
                options=options,
                min_values=1,
                max_values=1,
            )

        async def callback(self, interaction):
            await callback(interaction)

    return SelectView()


class SupplyPanelView(BaseView):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label="Запросить поставку",
        style=discord.ButtonStyle.success,
        emoji="📦",
        custom_id="supply_request_btn",
    )
    async def request(self, interaction, _):
        options = [
            discord.SelectOption(label=t, value=t)
            for t in ("ОБ-7", "РЛС", "ВС")
        ]

        async def on_pick(sel_interaction):
            supply_type = sel_interaction.data["values"][0]
            user = sel_interaction.user

            emb = discord.Embed(
                title="📦 Запрос поставки",
                description=f"Запрос поставки от {user.mention}",
                color=discord.Color.green(),
                timestamp=datetime.now(_msk),
            )
            emb.add_field(
                name="Запросил",
                value=user.mention,
                inline=False,
            )
            emb.add_field(
                name="Организация",
                value=_get_org(user.id),
                inline=False,
            )
            emb.add_field(
                name="Тип поставки",
                value=supply_type,
                inline=False,
            )
            emb.set_footer(
                text=f"ID заявителя: {user.id} • Тип: ПОСТАВКА"
            )

            await sel_interaction.response.send_message(
                "Запрос отправлен!",
                ephemeral=True,
            )

            await sel_interaction.channel.send(
                embed=emb,
                view=SupplyDecideView(),
            )

            asyncio.create_task(
                _post_panel(
                    sel_interaction.channel,
                    "supply",
                    _supply_panel_embed,
                    SupplyPanelView(),
                )
            )

        await interaction.response.send_message(
            "Выбери тип поставки:",
            ephemeral=True,
            view=_quick_select(options, on_pick),
        )


class SupplyDecideView(BaseView):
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
        label="✅",
        style=discord.ButtonStyle.success,
        custom_id="sup_approve",
    )
    async def approve(self, interaction, _):
        if not await self._common(interaction):
            return

        await _mark_decided(interaction, "✅")
        await interaction.response.send_message(
            "Поставка одобрена.",
            ephemeral=True,
        )

    @discord.ui.button(
        label="❌",
        style=discord.ButtonStyle.danger,
        custom_id="sup_deny",
    )
    async def deny(self, interaction, _):
        if not await self._common(interaction):
            return

        await _mark_decided(interaction, "❌")
        await interaction.response.send_message(
            "Поставка отклонена.",
            ephemeral=True,
        )
