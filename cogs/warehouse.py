
import asyncio
import discord
from discord import ui
from datetime import datetime

from cogs.base import BaseView, BaseModal


_wh_temp = None
_post_panel = None
_warehouse_panel_embed = None
_staff_check = None
_parse_footer = None
_find_channel = None
_get_static = None
_mark_decided = None
_msk = None


def configure_warehouse(
    wh_temp,
    post_panel,
    warehouse_panel_embed,
    staff_check,
    parse_footer,
    find_channel,
    get_static,
    mark_decided,
    msk,
):
    global _wh_temp, _post_panel, _warehouse_panel_embed
    global _staff_check, _parse_footer, _find_channel
    global _get_static, _mark_decided, _msk

    _wh_temp = wh_temp
    _post_panel = post_panel
    _warehouse_panel_embed = warehouse_panel_embed
    _staff_check = staff_check
    _parse_footer = parse_footer
    _find_channel = find_channel
    _get_static = get_static
    _mark_decided = mark_decided
    _msk = msk


class WarehouseModal1(BaseModal):
    def __init__(self):
        super().__init__(title="Запрос склада — часть 1 из 2")

        self.add_item(ui.TextInput(
            label="Аптечки",
            max_length=100,
            required=False,
            placeholder="кол-во или —",
        ))
        self.add_item(ui.TextInput(
            label="Сотики",
            max_length=100,
            required=False,
            placeholder="кол-во или —",
        ))
        self.add_item(ui.TextInput(
            label="Оружие",
            max_length=100,
            required=False,
            placeholder="кол-во или —",
        ))
        self.add_item(ui.TextInput(
            label="Материалы",
            max_length=100,
            required=False,
            placeholder="кол-во или —",
        ))
        self.add_item(ui.TextInput(
            label="Обезбол",
            max_length=100,
            required=False,
            placeholder="кол-во или —",
        ))

    async def on_submit(self, interaction):
        _wh_temp[interaction.user.id] = {
            "Аптечки": self.children[0].value,
            "Сотики": self.children[1].value,
            "Оружие": self.children[2].value,
            "Материалы": self.children[3].value,
            "Обезбол": self.children[4].value,
        }

        await interaction.response.send_message(
            "Часть 1 сохранена! Нажми кнопку, чтобы заполнить часть 2 (Дефики, Другое).",
            ephemeral=True,
            view=WarehouseStep2View(),
        )


class WarehouseStep2View(BaseView):
    def __init__(self):
        super().__init__(timeout=300)

    @discord.ui.button(
        label="Заполнить часть 2",
        style=discord.ButtonStyle.primary,
        emoji="➡️",
        custom_id="wh_step2_btn",
    )
    async def step2(self, interaction, _):
        await interaction.response.send_modal(WarehouseModal2())


class WarehouseModal2(BaseModal):
    def __init__(self):
        super().__init__(title="Запрос склада — часть 2 из 2")

        self.add_item(ui.TextInput(
            label="Дефики",
            max_length=100,
            required=False,
            placeholder="кол-во или —",
        ))
        self.add_item(ui.TextInput(
            label="Другое",
            style=discord.TextStyle.paragraph,
            max_length=200,
            required=False,
        ))

    async def on_submit(self, interaction):
        vals = _wh_temp.pop(interaction.user.id, None)

        if not vals:
            return await interaction.response.send_message(
                "Данные первой части не найдены — начни заново с кнопки «Запросить склад».",
                ephemeral=True,
            )

        vals["Дефики"] = self.children[0].value
        vals["Другое"] = self.children[1].value

        user = interaction.user

        emb = discord.Embed(
            title="🎒 Запрос склада",
            description=f"Запрос склада от {user.mention}",
            color=discord.Color.orange(),
            timestamp=datetime.now(_msk),
        )

        emb.set_author(
            name=user.display_name,
            icon_url=user.display_avatar.url,
        )

        for name, value in vals.items():
            emb.add_field(
                name=name,
                value=value or "—",
                inline=True,
            )

        emb.set_footer(
            text=f"ID заявителя: {user.id} • Тип: СКЛАД"
        )

        await interaction.response.send_message(
            "Запрос отправлен!",
            ephemeral=True,
        )

        await interaction.channel.send(
            f"{user.mention}",
            embed=emb,
            view=WarehouseDecideView(),
        )

        asyncio.create_task(
            _post_panel(
                interaction.channel,
                "warehouse",
                _warehouse_panel_embed,
                WarehousePanelView(),
            )
        )


class WarehousePanelView(BaseView):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label="Запросить склад",
        style=discord.ButtonStyle.primary,
        emoji="🪓",
        custom_id="wh_request_btn",
    )
    async def request(self, interaction, _):
        await interaction.response.send_modal(WarehouseModal1())


class WarehouseDecideView(BaseView):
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
        custom_id="wh_approve",
    )
    async def approve(self, interaction, _):
        if not await self._common(interaction):
            return

        applicant_id, _, emb = _parse_footer(interaction.message)

        member = (
            interaction.guild.get_member(applicant_id)
            or await interaction.guild.fetch_member(applicant_id)
        )

        ch = _find_channel(interaction.guild, "аудит склад")

        if ch:
            items = "\n".join(
                f"**{f.name}:** {f.value}"
                for f in emb.fields
            )

            aemb = discord.Embed(
                title="🪓 ВЫДАЧА СО СКЛАДА",
                description=(
                    f"{interaction.user.mention} "
                    f"(`{_get_static(interaction.user.id)}`) "
                    f"выдал {member.mention} "
                    f"(`{_get_static(applicant_id)}`):"
                ),
                color=discord.Color.orange(),
                timestamp=datetime.now(_msk),
            )

            aemb.add_field(
                name="Выдано",
                value=items,
                inline=False,
            )
            aemb.set_footer(text="Аудит склада • ВС РФ")

            await ch.send(embed=aemb)

        await _mark_decided(interaction, "✅")

        await interaction.response.send_message(
            "Запрос одобрен, аудит записан.",
            ephemeral=True,
        )

    @discord.ui.button(
        label="Отказать",
        style=discord.ButtonStyle.danger,
        emoji="❌",
        custom_id="wh_deny",
    )
    async def deny(self, interaction, _):
        if not await self._common(interaction):
            return

        await _mark_decided(interaction, "❌")

        await interaction.response.send_message(
            "Запрос отклонён.",
            ephemeral=True,
        )
