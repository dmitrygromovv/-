
import asyncio
import re
import discord

from cogs.base import BaseView


_data = None
_save_data = None
_has_staff = None
_get_field = None
_find_role = None
_batch_edit = None
_now_date = None
_audit_send = None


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


class ApproveView(BaseView):
    def __init__(self):
        super().__init__(timeout=None)

    async def _check(self, interaction):
        if not _has_staff(interaction):
            await interaction.response.send_message(
                "Одобрять/отклонять может только Штаб бригады.",
                ephemeral=True,
            )
            return False
        return True

    def _parse(self, message):
        emb = message.embeds[0] if message.embeds else None

        if not emb or not emb.footer.text:
            return None, None, None

        m = re.search(r"ID заявителя: (\d+) • Тип: (.+)", emb.footer.text)

        if not m:
            return None, None, None

        return int(m.group(1)), m.group(2), emb

    async def _finish(self, interaction, mark, text):
        msg = interaction.message
        emb = msg.embeds[0]

        emb.color = (
            discord.Color.green()
            if mark == "✅"
            else discord.Color.red()
        )

        emb.description = (emb.description or "") + f"\n\n{text}"

        await msg.edit(embed=emb, view=None)
        asyncio.create_task(msg.add_reaction(mark))

    @discord.ui.button(
        label="Одобрить",
        style=discord.ButtonStyle.success,
        emoji="✅",
        custom_id="app_approve",
    )
    async def approve(self, interaction, _):
        if not await self._check(interaction):
            return

        applicant_id, app_type, emb = self._parse(interaction.message)

        if applicant_id is None:
            return await interaction.response.send_message(
                "Не удалось разобрать заявку.",
                ephemeral=True,
            )

        member = (
            interaction.guild.get_member(applicant_id)
            or await interaction.guild.fetch_member(applicant_id)
        )

        name = _get_field(emb, "Имя Фамилия") or member.display_name
        static = _get_field(emb, "Номер паспорта (статик)") or "—"

        if app_type == "УКМБ":
            reason_field = "Прохождение УКМБ"
        else:
            reason_field = (
                _get_field(emb, "Призыв/Электронная заявка") or "—"
            )

        org = _get_field(emb, "Организация (сокращенно)") or "—"

        g = interaction.guild
        add, nick = [], None

        if app_type == "ВС РФ":
            add = [
                _find_role(g, "дисциплинарные взыскания"),
                _find_role(g, "подразделение"),
                _find_role(g, "академия"),
                _find_role(g, "военнослужащий"),
                _find_role(g, "должность"),
                _find_role(g, "звание"),
                _find_role(g, "рядовой"),
            ]
            nick = f"А | {name}"

        elif app_type == "УКМБ":
            add = [
                _find_role(g, "дисциплинарные взыскания"),
                _find_role(g, "подразделение"),
                _find_role(g, "курсант укмб"),
                _find_role(g, "военнослужащий"),
                _find_role(g, "должность"),
                _find_role(g, "звание"),
                _find_role(g, "рядовой"),
            ]
            nick = f"УКМБ | {name}"

        elif app_type == "ДОСТУП К ПОСТАВКАМ":
            add = [
                _find_role(g, "гости"),
                _find_role(g, "доступ к поставк"),
                _find_role(g, "государственный сотрудник"),
            ]
            nick = f"{org} | {name}"

        elif app_type == "ГОС СОТРУДНИК":
            add = [
                _find_role(g, "гости"),
                _find_role(g, "руководитель структуры"),
            ]
            nick = f"{org} | {name}"

        ok = await _batch_edit(
            member,
            add=add,
            nick=nick,
            reason=f"Одобрено {interaction.user}",
        )

        if not ok:
            return await interaction.response.send_message(
                "Не хватило прав: проверь, что роль бота выше выдаваемых ролей и есть право менять ники.",
                ephemeral=True,
            )

        rec = _data["statics"].setdefault(str(applicant_id), {})
        rec["static"] = static
        rec["name"] = name

        if org and org != "—":
            rec["org"] = org

        _data["join_dates"].setdefault(
            str(applicant_id),
            _now_date(),
        )

        _save_data(_data)

        if app_type in ("ВС РФ", "УКМБ"):
            asyncio.create_task(
                _audit_send(
                    g,
                    "ТРУДОУСТРОЙСТВО",
                    interaction.user,
                    member,
                    f"{interaction.user.mention} принял {member.mention} на службу",
                    static,
                    reason_field,
                    extra_fields=[("Тип заявки", app_type)],
                )
            )

        await interaction.response.send_message(
            f"Заявка одобрена: {member.mention}",
            ephemeral=True,
        )

        asyncio.create_task(
            self._finish(
                interaction,
                "✅",
                f"Проверил: {interaction.user.mention}",
            )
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

        await interaction.response.send_message(
            "Заявка отклонена.",
            ephemeral=True,
        )

        asyncio.create_task(
            self._finish(
                interaction,
                "❌",
                f"Проверил: {interaction.user.mention}",
            )
        )
