
import asyncio
import discord
from discord import ui

from cogs.base import BaseModal


_app_data = None
_save_data = None
_approve_view = None
_post_panel = None
_panel_embed = None
_panel_view = None


def configure_applications(data, save_data, approve_view, post_panel, panel_embed, panel_view):
    global _app_data, _save_data, _approve_view
    global _post_panel, _panel_embed, _panel_view

    _app_data = data
    _save_data = save_data
    _approve_view = approve_view
    _post_panel = post_panel
    _panel_embed = panel_embed
    _panel_view = panel_view


class ApplicantModal(BaseModal):
    app_type = "?"

    async def submit_app(self, interaction: discord.Interaction, fields: dict):
        user = interaction.user

        _app_data["statics"][str(user.id)] = {
            "static": fields.get("Номер паспорта (статик)", ""),
            "name": fields.get("Имя Фамилия", ""),
        }
        _save_data(_app_data)

        emb = discord.Embed(
            title=f"Заявка: {self.app_type}",
            description=f"Заявитель: {user.mention}",
            color=discord.Color.orange(),
        )

        for name, value in fields.items():
            emb.add_field(name=name, value=value or "—", inline=False)

        emb.set_footer(text=f"ID заявителя: {user.id} • Тип: {self.app_type}")

        await interaction.response.send_message(
            "Заявка отправлена на рассмотрение!", ephemeral=True
        )
        await interaction.channel.send(embed=emb, view=_approve_view())
        asyncio.create_task(
            _post_panel(interaction.channel, "roles", _panel_embed, _panel_view())
        )


class VSRFModal(ApplicantModal):
    app_type = "ВС РФ"

    def __init__(self):
        super().__init__(title="Заявка — ВС РФ")
        self.add_item(ui.TextInput(label="Имя Фамилия", placeholder="Иван Иванов", max_length=64))
        self.add_item(ui.TextInput(label="Номер паспорта (статик)", max_length=32))
        self.add_item(ui.TextInput(
            label="Призыв/Электронная заявка",
            max_length=32,
            placeholder="призыв или электронная заявка"
        ))

    def prefill(self, saved):
        self.children[0].default = saved.get("name", None)
        self.children[1].default = saved.get("static", None)

    async def on_submit(self, interaction):
        await self.submit_app(interaction, {
            "Имя Фамилия": self.children[0].value,
            "Номер паспорта (статик)": self.children[1].value,
            "Призыв/Электронная заявка": self.children[2].value,
        })


class UKMBModal(ApplicantModal):
    app_type = "УКМБ"

    def __init__(self):
        super().__init__(title="Заявка — УКМБ")
        self.add_item(ui.TextInput(label="Имя Фамилия", placeholder="Иван Иванов", max_length=64))
        self.add_item(ui.TextInput(label="Номер паспорта (статик)", max_length=32))

    def prefill(self, saved):
        self.children[0].default = saved.get("name", None)
        self.children[1].default = saved.get("static", None)

    async def on_submit(self, interaction):
        await self.submit_app(interaction, {
            "Имя Фамилия": self.children[0].value,
            "Номер паспорта (статик)": self.children[1].value,
        })


class SupplyModal(ApplicantModal):
    app_type = "ДОСТУП К ПОСТАВКАМ"

    def __init__(self):
        super().__init__(title="Заявка — Доступ к поставкам")
        self.add_item(ui.TextInput(label="Имя Фамилия", placeholder="Иван Иванов", max_length=64))
        self.add_item(ui.TextInput(label="Номер паспорта (статик)", max_length=32))
        self.add_item(ui.TextInput(label="Организация (сокращенно)", max_length=64))
        self.add_item(ui.TextInput(label="Удостоверение (ссылка)", max_length=200))

    def prefill(self, saved):
        self.children[0].default = saved.get("name", None)
        self.children[1].default = saved.get("static", None)

    async def on_submit(self, interaction):
        await self.submit_app(interaction, {
            "Имя Фамилия": self.children[0].value,
            "Номер паспорта (статик)": self.children[1].value,
            "Организация (сокращенно)": self.children[2].value,
            "Удостоверение (ссылка)": self.children[3].value,
        })


class GovModal(ApplicantModal):
    app_type = "ГОС СОТРУДНИК"

    def __init__(self):
        super().__init__(title="Заявка — Гос. сотрудник")
        self.add_item(ui.TextInput(label="Имя Фамилия", placeholder="Иван Иванов", max_length=64))
        self.add_item(ui.TextInput(label="Номер паспорта (статик)", max_length=32))
        self.add_item(ui.TextInput(
            label="Цель", style=discord.TextStyle.paragraph, max_length=300
        ))
        self.add_item(ui.TextInput(label="Организация (сокращенно)", max_length=64))
        self.add_item(ui.TextInput(label="Удостоверение (ссылка)", max_length=200))

    def prefill(self, saved):
        self.children[0].default = saved.get("name", None)
        self.children[1].default = saved.get("static", None)

    async def on_submit(self, interaction):
        await self.submit_app(interaction, {
            "Имя Фамилия": self.children[0].value,
            "Номер паспорта (статик)": self.children[1].value,
            "Цель": self.children[2].value,
            "Организация (сокращенно)": self.children[3].value,
            "Удостоверение (ссылка)": self.children[4].value,
        })
