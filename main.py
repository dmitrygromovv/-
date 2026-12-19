# -*- coding: utf-8 -*-
# pip install -U discord.py

import discord
import os
from dotenv import load_dotenv
from discord import app_commands, ui
from discord.ext import commands
import json, os, re, asyncio
from datetime import datetime, timezone, timedelta

# ==================== НАСТРОЙКИ ====================
load_dotenv()
TOKEN = os.getenv("DISCORD_TOKEN")
GUILD_ID = 1578839956938428466           # ID твоего сервера (ПКМ по серверу → Копировать ID)
DATA_FILE = "data.json" # файл с запомненными данными

STAFF_ROLE = "Штаб бригады"  # кто одобряет заявки (ищется по части названия)
MSK = timezone(timedelta(hours=3))

RANKS = [
    "Генерал армии", "Генерал-полковник", "Генерал-лейтенант", "Генерал-майор",
    "Полковник", "Подполковник", "Майор", "Капитан", "Старший лейтенант",
    "Лейтенант", "Младший лейтенант", "Старший прапорщик", "Прапорщик",
    "Старшина", "Старший сержант", "Сержант", "Младший сержант",
    "Ефрейтор", "Рядовой",
]

# Звания, при увольнении с которых человек попадает в ЧС
BLACKLIST_RANKS = ("Рядовой", "Ефрейтор", "Младший сержант")

UNITS = {
    "военная полиция":                      "ВП",
    "отдел кадров":                         "ОК",
    "батальон специального назначения ссо": "ССО",
    "батальон снабжения":                   "ОБС",
    "учебный батальон":                     "УБ",
    "медицинская":                          "МС",
    "академия":                             "А",
    "курсант укмб":                         "УКМБ",
    "временно без подразделения":           "ВБП",
}

# ==================== БОТ ====================
intents = discord.Intents.default()
intents.members = True

class VsrfBot(commands.Bot):
    async def setup_hook(self):
        # только ВЕЧНЫЕ вьюхи (timeout=None). WarehouseStep2View — временная,
        # живёт в личном сообщении со своим таймаутом и здесь не регистрируется.
        self.add_view(PanelView())
        self.add_view(ApproveView())
        self.add_view(PersonalCaseView())
        self.add_view(SupplyPanelView())
        self.add_view(SupplyDecideView())
        self.add_view(VacationPanelView())
        self.add_view(VacationDecideView())
        self.add_view(DismissalPanelView())
        self.add_view(DismissalDecideView())
        self.add_view(WarehousePanelView())
        self.add_view(WarehouseDecideView())
        guild = discord.Object(GUILD_ID)
        self.tree.copy_global_to(guild=guild)
        await self.tree.sync(guild=guild)
        await self.tree.sync()

bot = VsrfBot(command_prefix="!", intents=intents)

# ==================== ЗАЩИТА ОТ ПАДЕНИЙ ====================
class BaseView(discord.ui.View):
    """Все вью наследуются отсюда: истёкшее взаимодействие (10062)
    не роняет приложение, остальные ошибки показываются пользователю."""
    async def on_error(self, interaction, error, item):
        if isinstance(error, discord.NotFound) and getattr(error, "code", None) == 10062:
            return  # взаимодействие уже истекло — тихо игнорируем
        try:
            msg = "Произошла ошибка, попробуй ещё раз."
            if interaction.response.is_done():
                await interaction.followup.send(msg, ephemeral=True)
            else:
                await interaction.response.send_message(msg, ephemeral=True)
        except Exception:
            pass
        print(f"Ошибка в view: {error!r}")

class BaseModal(ui.Modal):
    async def on_error(self, interaction, error):
        if isinstance(error, discord.NotFound) and getattr(error, "code", None) == 10062:
            return
        try:
            msg = "Произошла ошибка, попробуй ещё раз."
            if interaction.response.is_done():
                await interaction.followup.send(msg, ephemeral=True)
            else:
                await interaction.response.send_message(msg, ephemeral=True)
        except Exception:
            pass
        print(f"Ошибка в modal: {error!r}")

@bot.tree.error
async def on_app_command_error(interaction, error):
    if isinstance(error, discord.NotFound) and getattr(error, "code", None) == 10062:
        return
    print(f"Ошибка в команде: {error!r}")

# ==================== ХРАНИЛИЩЕ ====================
def load_data():
    if os.path.exists(DATA_FILE):
        with open(DATA_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return {}

def save_data(d):
    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=2)

data = load_data()
data.setdefault("statics", {})
data.setdefault("panels", {})
data.setdefault("join_dates", {})

# временное хранилище для склада (часть 1 → часть 2)
wh_temp = {}

# ==================== ХЕЛПЕРЫ ====================
def clean(s: str) -> str:
    """Нормализация для поиска по примерному названию."""
    s = s.lower().replace("ё", "е")
    s = re.sub(r"[^a-zа-я0-9 ]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()

def find_role(guild, *keywords):
    """Сначала точное совпадение по нормализованному названию,
    потом подстрока (самая короткая роль, чтобы «Сержант» не цеплял «Младшего»)."""
    for kw in keywords:
        cw = clean(kw)
        for r in guild.roles:
            if not r.managed and clean(r.name) == cw:
                return r
    for kw in keywords:
        cw = clean(kw)
        best = None
        for r in guild.roles:
            if r.managed:
                continue
            if cw in clean(r.name):
                if best is None or len(r.name) < len(best.name):
                    best = r
        if best:
            return best
    return None

def find_channel(guild, *keywords):
    for kw in keywords:
        cw = clean(kw)
        for ch in guild.text_channels:
            if clean(ch.name) == cw:
                return ch
    for kw in keywords:
        cw = clean(kw)
        best = None
        for ch in guild.text_channels:
            if cw in clean(ch.name):
                if best is None or len(ch.name) < len(best.name):
                    best = ch
        if best:
            return best
    return None

def has_staff(interaction) -> bool:
    return find_role(interaction.guild, STAFF_ROLE) in interaction.user.roles

def now_date():
    return datetime.now(MSK).strftime("%d.%m.%Y")

def get_static(user_id) -> str:
    return data["statics"].get(str(user_id), {}).get("static", "—") or "—"

def get_saved_name(user_id) -> str:
    return data["statics"].get(str(user_id), {}).get("name", "") or ""

def get_org(user_id) -> str:
    return data["statics"].get(str(user_id), {}).get("org", "") or "—"

def get_field(embed, name):
    for f in embed.fields:
        if clean(f.name) == clean(name):
            return f.value
    return None

def current_rank_idx(member):
    for role in member.roles:
        cr = clean(role.name)
        for i, rank in enumerate(RANKS):
            if clean(rank) == cr:
                return i
    return None

def current_rank(member):
    idx = current_rank_idx(member)
    return RANKS[idx] if idx is not None else None

def is_rank_role(role) -> bool:
    cr = clean(role.name)
    return any(clean(r) == cr for r in RANKS)

def current_unit_role(member):
    for role in member.roles:
        if role.managed:
            continue
        cn = clean(role.name)
        for key in UNITS:
            if key in cn:
                return role
    return None

def clean_name(member):
    dn = member.display_name
    return dn.split("|", 1)[1].strip() if "|" in dn else dn

# ==================== БЫСТРЫЙ ПАКЕТНЫЙ РЕДАКТОР ====================
async def batch_edit(member, add=None, remove=None, nick=None, reason=""):
    """Роли и ник меняются ОДНИМ запросом к Discord вместо нескольких.
    Возвращает True, если всё прошло, False — если что-то не хватило прав."""
    add = [r for r in (add or []) if r]
    remove = [r for r in (remove or []) if r]
    if not add and not remove and nick is None:
        return True
    roles = [r for r in member.roles if r not in remove]
    for r in add:
        if r not in roles:
            roles.append(r)
    payload = {"reason": reason, "roles": roles}
    if nick is not None:
        payload["nick"] = nick
    try:
        await member.edit(**payload)
        return True
    except discord.Forbidden:
        ok_roles = True
        try:
            await member.edit(reason=reason, roles=roles)
        except (discord.Forbidden, discord.HTTPException):
            ok_roles = False
        if nick is not None:
            try:
                await member.edit(reason=reason, nick=nick)
            except (discord.Forbidden, discord.HTTPException):
                pass
        return ok_roles

async def set_rank(member, rank_name, reason):
    """Заменяет старую роль-звание на новую одним запросом."""
    new_role = find_role(member.guild, rank_name)
    if new_role is None:
        raise RuntimeError(f"Роль звания «{rank_name}» не найдена на сервере")
    old = [r for r in member.roles if not r.managed and is_rank_role(r) and r != new_role]
    await batch_edit(member, add=[new_role], remove=old, reason=reason)

def unit_nick(member, unit_key):
    prefix = UNITS[unit_key]
    if prefix == "ССО":
        return "ССО"
    return f"{prefix} | {clean_name(member)}"

async def staff_check(interaction) -> bool:
    if not has_staff(interaction):
        await interaction.response.send_message("Доступно только Штабу бригады.", ephemeral=True)
        return False
    return True

# ==================== ПАНЕЛИ (УПРАВЛЕНИЕ) ====================
async def post_panel(channel, key, embed, view):
    """Панель всегда внизу. Пересоздаём только если панель уже не последнее
    сообщение в канале — это бережёт лимиты и снижает задержки."""
    pid = data["panels"].get(key)
    if pid and str(channel.last_message_id) == str(pid):
        return  # панель уже последняя — ничего не делаем
    if pid:
        try:
            old = await channel.fetch_message(pid)
            await old.delete()
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            pass
    msg = await channel.send(embed=embed, view=view)
    data["panels"][key] = msg.id
    save_data(data)

PANEL_EMBED = discord.Embed(
    title="📋 ПОЛУЧЕНИЕ РОЛИ",
    description="Выбери нужную кнопку ниже и заполни форму заявки.",
    color=discord.Color.gold(),
)
SUPPLY_PANEL_EMBED = discord.Embed(
    title="📦 ЗАПРОС ПОСТАВКИ",
    description="Нажми кнопку ниже, чтобы запросить поставку (ОБ-7 / РЛС / ВС).",
    color=discord.Color.green(),
)
VACATION_PANEL_EMBED = discord.Embed(
    title="🏖 ООС — ОТПУСК",
    description="Нажми кнопку ниже, чтобы подать запрос на отпуск.",
    color=discord.Color.gold(),
)
DISMISSAL_PANEL_EMBED = discord.Embed(
    title="🚪 РАПОРТА — УВОЛЬНЕНИЕ",
    description="Нажми кнопку ниже, чтобы подать рапорт на увольнение.",
    color=discord.Color.red(),
)
WAREHOUSE_PANEL_EMBED = discord.Embed(
    title="🪓 ЗАПРОС СКЛАДА",
    description="Нажми кнопку ниже, чтобы запросить выдачу со склада (2 шага).",
    color=discord.Color.orange(),
)

class PanelView(BaseView):
    def __init__(self):
        super().__init__(timeout=None)

    async def _open_modal(self, interaction, modal):
        saved = data["statics"].get(str(interaction.user.id), {})
        if hasattr(modal, "prefill"):
            modal.prefill(saved)
        await interaction.response.send_modal(modal)

    @discord.ui.button(label="ВС РФ", style=discord.ButtonStyle.primary, custom_id="panel_vsrf")
    async def vsrf(self, interaction, _):
        await self._open_modal(interaction, VSRFModal())

    @discord.ui.button(label="УКМБ", style=discord.ButtonStyle.primary, custom_id="panel_ukmb")
    async def ukmb(self, interaction, _):
        await self._open_modal(interaction, UKMBModal())

    @discord.ui.button(label="Доступ к поставкам", style=discord.ButtonStyle.success, custom_id="panel_supply")
    async def supply(self, interaction, _):
        await self._open_modal(interaction, SupplyModal())

    @discord.ui.button(label="Гос. сотрудник", style=discord.ButtonStyle.secondary, custom_id="panel_gov")
    async def gov(self, interaction, _):
        await self._open_modal(interaction, GovModal())

# ==================== ЗАЯВКИ НА РОЛИ (МОДАЛКИ) ====================
class ApplicantModal(BaseModal):
    app_type = "?"

    async def submit_app(self, interaction: discord.Interaction, fields: dict):
        user = interaction.user
        data["statics"][str(user.id)] = {
            "static": fields.get("Номер паспорта (статик)", ""),
            "name": fields.get("Имя Фамилия", ""),
        }
        save_data(data)

        emb = discord.Embed(
            title=f"Заявка: {self.app_type}",
            description=f"Заявитель: {user.mention}",
            color=discord.Color.orange(),
        )
        for name, value in fields.items():
            emb.add_field(name=name, value=value or "—", inline=False)
        emb.set_footer(text=f"ID заявителя: {user.id} • Тип: {self.app_type}")

        await interaction.response.send_message("Заявка отправлена на рассмотрение!", ephemeral=True)
        await interaction.channel.send(embed=emb, view=ApproveView())
        asyncio.create_task(post_panel(interaction.channel, "roles", PANEL_EMBED, PanelView()))

class VSRFModal(ApplicantModal):
    app_type = "ВС РФ"

    def __init__(self):
        super().__init__(title="Заявка — ВС РФ")
        self.add_item(ui.TextInput(label="Имя Фамилия", placeholder="Иван Иванов", max_length=64))
        self.add_item(ui.TextInput(label="Номер паспорта (статик)", max_length=32))
        self.add_item(ui.TextInput(label="Призыв/Электронная заявка", max_length=32,
                                   placeholder="призыв или электронная заявка"))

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
        self.add_item(ui.TextInput(label="Цель", style=discord.TextStyle.paragraph, max_length=300))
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

# ==================== ОДОБРЕНИЕ / ОТКАЗ (РОЛИ) ====================
class ApproveView(BaseView):
    def __init__(self):
        super().__init__(timeout=None)

    async def _check(self, interaction):
        if not has_staff(interaction):
            await interaction.response.send_message("Одобрять/отклонять может только Штаб бригады.", ephemeral=True)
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
        emb.color = discord.Color.green() if mark == "✅" else discord.Color.red()
        emb.description = (emb.description or "") + f"\n\n{text}"
        await msg.edit(embed=emb, view=None)
        asyncio.create_task(msg.add_reaction(mark))

    @discord.ui.button(label="Одобрить", style=discord.ButtonStyle.success, emoji="✅", custom_id="app_approve")
    async def approve(self, interaction, _):
        if not await self._check(interaction):
            return
        applicant_id, app_type, emb = self._parse(interaction.message)
        if applicant_id is None:
            return await interaction.response.send_message("Не удалось разобрать заявку.", ephemeral=True)
        member = interaction.guild.get_member(applicant_id) or await interaction.guild.fetch_member(applicant_id)
        name = get_field(emb, "Имя Фамилия") or member.display_name
        static = get_field(emb, "Номер паспорта (статик)") or "—"
        if app_type == "УКМБ":
            reason_field = "Прохождение УКМБ"
        else:
            reason_field = get_field(emb, "Призыв/Электронная заявка") or "—"
        org = get_field(emb, "Организация (сокращенно)") or "—"

        g = interaction.guild
        add, nick = [], None
        if app_type == "ВС РФ":
            add = [find_role(g, "дисциплинарные взыскания"), find_role(g, "подразделение"),
                   find_role(g, "академия"), find_role(g, "военнослужащий"),
                   find_role(g, "должность"), find_role(g, "звание"),
                   find_role(g, "рядовой")]
            nick = f"А | {name}"
        elif app_type == "УКМБ":
            add = [find_role(g, "дисциплинарные взыскания"), find_role(g, "подразделение"),
                   find_role(g, "курсант укмб"), find_role(g, "военнослужащий"),
                   find_role(g, "должность"), find_role(g, "звание"),
                   find_role(g, "рядовой")]
            nick = f"УКМБ | {name}"
        elif app_type == "ДОСТУП К ПОСТАВКАМ":
            add = [find_role(g, "гости"), find_role(g, "доступ к поставк"),
                   find_role(g, "государственный сотрудник")]
            nick = f"{org} | {name}"
        elif app_type == "ГОС СОТРУДНИК":
            add = [find_role(g, "гости"), find_role(g, "руководитель структуры")]
            nick = f"{org} | {name}"

        ok = await batch_edit(member, add=add, nick=nick, reason=f"Одобрено {interaction.user}")
        if not ok:
            return await interaction.response.send_message(
                "Не хватило прав: проверь, что роль бота выше выдаваемых ролей и есть право менять ники.",
                ephemeral=True)

        rec = data["statics"].setdefault(str(applicant_id), {})
        rec["static"] = static
        rec["name"] = name
        if org and org != "—":
            rec["org"] = org
        data["join_dates"].setdefault(str(applicant_id), now_date())
        save_data(data)

        if app_type in ("ВС РФ", "УКМБ"):
            asyncio.create_task(audit_send(g, "ТРУДОУСТРОЙСТВО", interaction.user, member,
                                           f"{interaction.user.mention} принял {member.mention} на службу",
                                           static, reason_field,
                                           extra_fields=[("Тип заявки", app_type)]))

        await interaction.response.send_message(f"Заявка одобрена: {member.mention}", ephemeral=True)
        asyncio.create_task(self._finish(interaction, "✅", f"Проверил: {interaction.user.mention}"))

    @discord.ui.button(label="Отказать", style=discord.ButtonStyle.danger, emoji="❌", custom_id="app_deny")
    async def deny(self, interaction, _):
        if not await self._check(interaction):
            return
        await interaction.response.send_message("Заявка отклонена.", ephemeral=True)
        asyncio.create_task(self._finish(interaction, "❌", f"Проверил: {interaction.user.mention}"))

# ==================== КАДРОВЫЙ АУДИТ (КАРТОЧКИ) ====================
def _audit_embed(kind: str, actor, target, description: str, static: str,
                 reason: str, extra_fields=None) -> discord.Embed:
    styles = {
        "ТРУДОУСТРОЙСТВО": discord.Color.green(),
        "ПОВЫШЕНИЕ":       discord.Color.gold(),
        "ПОНИЖЕНИЕ":       discord.Color.orange(),
        "УВОЛЬНЕНИЕ":      discord.Color.red(),
        "ПОДРАЗДЕЛЕНИЕ":   discord.Color.blurple(),
    }
    icons = {
        "ТРУДОУСТРОЙСТВО": "📋",
        "ПОВЫШЕНИЕ":       "⬆️",
        "ПОНИЖЕНИЕ":       "⬇️",
        "УВОЛЬНЕНИЕ":      "🚪",
        "ПОДРАЗДЕЛЕНИЕ":   "🛡️",
    }
    emb = discord.Embed(
        title=f"{icons.get(kind, '📝')} {kind}",
        description=description,
        color=styles.get(kind, discord.Color.greyple()),
        timestamp=datetime.now(MSK),
    )
    emb.set_author(name=actor.display_name, icon_url=actor.display_avatar.url)
    emb.set_thumbnail(url=target.display_avatar.url)
    emb.add_field(name="Статик", value=static, inline=True)
    emb.add_field(name="Дата", value=now_date(), inline=True)
    emb.add_field(name="Причина", value=reason, inline=False)
    for name, value in (extra_fields or []):
        emb.add_field(name=name, value=value, inline=False)
    emb.set_footer(text="Кадровый аудит • ВС РФ")
    return emb

async def audit_send(guild, kind, actor, target, description, static, reason,
                     extra_fields=None):
    ch = find_channel(guild, "кадровый аудит")
    if ch:
        await ch.send(f"{actor.mention} ➜ {target.mention}",
                      embed=_audit_embed(kind, actor, target, description,
                                         static, reason, extra_fields))

async def blacklist_send(guild, name, static):
    ch = find_channel(guild, "черный список")
    if ch:
        emb = discord.Embed(
            title="⛔ ЧЁРНЫЙ СПИСОК",
            description=f"**{name}**, статик `{static}`, занесён в черный список "
                        f"на 14 дней за непрохождение академии.",
            color=discord.Color.dark_red(),
            timestamp=datetime.now(MSK),
        )
        emb.set_footer(text="Кадровый аудит • ВС РФ")
        await ch.send(embed=emb)

# ==================== ОБЩЕЕ ДЛЯ ЗАПРОСОВ ====================
class ReasonModal(BaseModal):
    def __init__(self, title, callback):
        super().__init__(title=title)
        self.reason = ui.TextInput(label="Причина", style=discord.TextStyle.paragraph, max_length=200)
        self.add_item(self.reason)
        self.callback = callback

    async def on_submit(self, interaction):
        await self.callback(interaction, self.reason.value)

def _quick_select(options, callback):
    view = BaseView(timeout=120)

    async def pick(interaction):
        await callback(interaction)

    sel = ui.Select(placeholder="Выбери вариант...", options=options)
    sel.callback = pick
    view.add_item(sel)
    return view

def parse_footer(message):
    emb = message.embeds[0] if message.embeds else None
    if not emb or not emb.footer.text:
        return None, None, None
    m = re.search(r"ID заявителя: (\d+) • Тип: (.+)", emb.footer.text)
    if not m:
        return None, None, None
    return int(m.group(1)), m.group(2), emb

async def mark_decided(interaction, mark):
    """Помечает запрос: добавляет «Рассмотрел», ставит реакцию, убирает кнопки."""
    msg = interaction.message
    if not msg.embeds:
        await msg.edit(view=None)
        return
    emb = msg.embeds[0]
    emb.description = (emb.description or "") + f"\n\nРассмотрел - {interaction.user.mention}"
    await msg.edit(embed=emb, view=None)
    asyncio.create_task(msg.add_reaction(mark))

# ==================== ЛИЧНОЕ ДЕЛО ====================
class EditCaseModal(BaseModal):
    def __init__(self, member, member_id):
        super().__init__(title="Редактирование дела")
        self.member_id = member_id
        saved = data["statics"].get(str(member_id), {})
        self.name_in = ui.TextInput(label="Имя Фамилия", max_length=64,
                                    default=saved.get("name") or clean_name(member))
        self.static_in = ui.TextInput(label="Номер паспорта (статик)", max_length=32,
                                      default=saved.get("static") or "")
        self.add_item(self.name_in)
        self.add_item(self.static_in)

    async def on_submit(self, interaction):
        rec = data["statics"].setdefault(str(self.member_id), {})
        rec["name"] = self.name_in.value
        rec["static"] = self.static_in.value
        save_data(data)
        emb = interaction.message.embeds[0]
        for f in emb.fields:
            if f.name == "Фамилия Имя":
                f.value = self.name_in.value
            elif f.name == "Статик":
                f.value = self.static_in.value
        await interaction.response.edit_message(embed=emb)
        await interaction.followup.send("Личное дело обновлено ✅", ephemeral=True)

class PersonalCaseView(BaseView):
    def __init__(self):
        super().__init__(timeout=None)

    def _target(self, interaction):
        m = re.search(r"ID: (\d+)", interaction.message.embeds[0].footer.text)
        return int(m.group(1)) if m else None

    async def _guard(self, interaction):
        if not has_staff(interaction):
            await interaction.response.send_message("Доступно только Штабу бригады.", ephemeral=True)
            return None
        tid = self._target(interaction)
        if tid is None:
            await interaction.response.send_message("Не удалось определить участника.", ephemeral=True)
            return None
        return interaction.guild.get_member(tid) or await interaction.guild.fetch_member(tid)

    def _rank_options(self, idx, direction):
        if direction == "up":
            options = RANKS[:idx]
        else:
            options = RANKS[idx + 1:] if idx is not None else RANKS
        return [discord.SelectOption(label=r, value=r) for r in options] or \
               [discord.SelectOption(label="Нет доступных званий", value="-")]

    @discord.ui.button(label="Повысить", style=discord.ButtonStyle.success, custom_id="ld_promote")
    async def promote(self, interaction, _):
        member = await self._guard(interaction)
        if not member:
            return
        idx = current_rank_idx(member)
        if idx is None:
            idx = len(RANKS) - 1
        options = self._rank_options(idx, "up")

        async def on_pick(sel_interaction):
            rank = sel_interaction.data["values"][0]
            if rank == "-":
                return

            async def apply(inter, reason):
                try:
                    await set_rank(member, rank, f"Повышение: {inter.user}")
                except RuntimeError as e:
                    return await inter.response.send_message(str(e), ephemeral=True)
                await inter.response.send_message(f"{member.mention} повышен до «{rank}».", ephemeral=True)
                asyncio.create_task(audit_send(interaction.guild, "ПОВЫШЕНИЕ", inter.user, member,
                                               f"{inter.user.mention} повысил {member.mention} до звания **{rank}**",
                                               get_static(member.id), reason))

            await sel_interaction.response.send_modal(ReasonModal("Причина повышения", apply))

        await interaction.response.send_message(
            "Выбери звание:", ephemeral=True, view=_quick_select(options, on_pick))

    @discord.ui.button(label="Понизить", style=discord.ButtonStyle.secondary, custom_id="ld_demote")
    async def demote(self, interaction, _):
        member = await self._guard(interaction)
        if not member:
            return
        idx = current_rank_idx(member)
        options = self._rank_options(idx, "down")

        async def on_pick(sel_interaction):
            rank = sel_interaction.data["values"][0]
            if rank == "-":
                return

            async def apply(inter, reason):
                try:
                    await set_rank(member, rank, f"Понижение: {inter.user}")
                except RuntimeError as e:
                    return await inter.response.send_message(str(e), ephemeral=True)
                await inter.response.send_message(f"{member.mention} понижен до «{rank}».", ephemeral=True)
                asyncio.create_task(audit_send(interaction.guild, "ПОНИЖЕНИЕ", inter.user, member,
                                               f"{inter.user.mention} понизил {member.mention} до звания **{rank}**",
                                               get_static(member.id), reason))

            await sel_interaction.response.send_modal(ReasonModal("Причина понижения", apply))

        await interaction.response.send_message("Выбери звание:", ephemeral=True, view=_quick_select(options, on_pick))

    @discord.ui.button(label="Уволить", style=discord.ButtonStyle.danger, custom_id="ld_fire")
    async def fire(self, interaction, _):
        member = await self._guard(interaction)
        if not member:
            return

        async def apply(inter, reason):
            rank_now = current_rank(member)
            remove = [r for r in member.roles if not r.managed and r != interaction.guild.default_role]
            name = get_saved_name(member.id) or clean_name(member)
            if rank_now in BLACKLIST_RANKS:
                nick = f"Уволен + ЧС | {name}"
            else:
                nick = f"Уволен | {name}"
            await batch_edit(member, remove=remove, nick=nick, reason=f"Увольнение: {inter.user}")
            await inter.response.send_message(f"{member.mention} уволен.", ephemeral=True)
            asyncio.create_task(audit_send(interaction.guild, "УВОЛЬНЕНИЕ", inter.user, member,
                                           f"{inter.user.mention} уволил {member.mention}",
                                           get_static(member.id), reason,
                                           extra_fields=[("Тип", "Личное дело")] +
                                                        ([("Чёрный список", "Занесён на 14 дней за непрохождение академии")]
                                                         if rank_now in BLACKLIST_RANKS else [])))
            if rank_now in BLACKLIST_RANKS:
                asyncio.create_task(blacklist_send(interaction.guild, name, get_static(member.id)))

        await interaction.response.send_modal(ReasonModal("Причина увольнения", apply))

    @discord.ui.button(label="Подразделение", style=discord.ButtonStyle.primary, custom_id="ld_unit")
    async def unit(self, interaction, _):
        member = await self._guard(interaction)
        if not member:
            return
        options = [discord.SelectOption(label=r.name, value=key)
                   for key in UNITS
                   for r in [find_role(interaction.guild, key)]
                   if r]

        async def on_pick(sel_interaction):
            unit_key = sel_interaction.data["values"][0]
            new_role = find_role(interaction.guild, unit_key)
            old_role = current_unit_role(member)

            async def apply(inter, reason):
                remove = [old_role] if old_role and old_role in member.roles else []
                await batch_edit(member, add=[new_role], remove=remove,
                                 nick=unit_nick(member, unit_key),
                                 reason=f"Подразделение: {inter.user}")
                await inter.response.send_message(f"{member.mention} → {new_role.name}", ephemeral=True)
                asyncio.create_task(audit_send(interaction.guild, "ПОДРАЗДЕЛЕНИЕ", inter.user, member,
                                               f"{inter.user.mention} принял {member.mention} в подразделение **{new_role.name}**",
                                               get_static(member.id), reason,
                                               extra_fields=[("Префикс ника", f"`{UNITS[unit_key]}`")]))

            await sel_interaction.response.send_modal(ReasonModal("Причина перевода", apply))

        await interaction.response.send_message("Выбери подразделение:", ephemeral=True, view=_quick_select(options, on_pick))

    @discord.ui.button(label="Редактировать", style=discord.ButtonStyle.secondary, custom_id="ld_edit")
    async def edit_btn(self, interaction, _):
        member = await self._guard(interaction)
        if not member:
            return
        await interaction.response.send_modal(EditCaseModal(member, member.id))

    @discord.ui.button(label="Скрыть", style=discord.ButtonStyle.grey, emoji="❌", custom_id="ld_hide")
    async def hide(self, interaction, _):
        await interaction.response.edit_message(content="❎ Личное дело закрыто.", embed=None, view=None)

async def _personal_case_impl(interaction: discord.Interaction, member: discord.Member):
    join_date = data["join_dates"].get(str(member.id))
    if not join_date and member.joined_at:
        join_date = member.joined_at.strftime("%d.%m.%Y")

    rank = current_rank(member)
    unit = current_unit_role(member)

    emb = discord.Embed(title="ЛИЧНОЕ ДЕЛО", color=discord.Color.blurple())
    emb.set_author(name=member.display_name, icon_url=member.display_avatar.url)
    emb.set_thumbnail(url=member.display_avatar.url)
    emb.add_field(name="Фамилия Имя", value=get_saved_name(member.id) or clean_name(member), inline=False)
    emb.add_field(name="Статик", value=get_static(member.id), inline=False)
    emb.add_field(name="Дата вступления", value=join_date or "—", inline=False)
    emb.add_field(name="Звание", value=rank or "—", inline=False)
    emb.add_field(name="Подразделение", value=unit.name if unit else "—", inline=False)
    emb.set_footer(text=f"ID: {member.id}")
    await interaction.response.send_message(embed=emb, view=PersonalCaseView(), ephemeral=True)

@bot.tree.context_menu(name="Личное дело")
async def personal_case_menu(interaction: discord.Interaction, member: discord.Member):
    await _personal_case_impl(interaction, member)

# ==================== ЗАПРОС ПОСТАВКИ ====================
class SupplyPanelView(BaseView):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Запросить поставку", style=discord.ButtonStyle.success,
                       emoji="📦", custom_id="supply_request_btn")
    async def request(self, interaction, _):
        options = [discord.SelectOption(label=t, value=t) for t in ("ОБ-7", "РЛС", "ВС")]

        async def on_pick(sel_interaction):
            supply_type = sel_interaction.data["values"][0]
            user = sel_interaction.user
            emb = discord.Embed(
                title="📦 Запрос поставки",
                description=f"Запрос поставки от {user.mention}",
                color=discord.Color.green(),
                timestamp=datetime.now(MSK),
            )
            emb.add_field(name="Запросил", value=user.mention, inline=False)
            emb.add_field(name="Организация", value=get_org(user.id), inline=False)
            emb.add_field(name="Тип поставки", value=supply_type, inline=False)
            emb.set_footer(text=f"ID заявителя: {user.id} • Тип: ПОСТАВКА")
            await sel_interaction.response.send_message("Запрос отправлен!", ephemeral=True)
            await sel_interaction.channel.send(embed=emb, view=SupplyDecideView())
            asyncio.create_task(post_panel(sel_interaction.channel, "supply", SUPPLY_PANEL_EMBED, SupplyPanelView()))

        await interaction.response.send_message(
            "Выбери тип поставки:", ephemeral=True, view=_quick_select(options, on_pick))

class SupplyDecideView(BaseView):
    def __init__(self):
        super().__init__(timeout=None)

    async def _common(self, interaction):
        if not await staff_check(interaction):
            return False
        applicant_id, _, _ = parse_footer(interaction.message)
        if applicant_id is None:
            await interaction.response.send_message("Не удалось разобрать запрос.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="✅", style=discord.ButtonStyle.success, custom_id="sup_approve")
    async def approve(self, interaction, _):
        if not await self._common(interaction):
            return
        await mark_decided(interaction, "✅")
        await interaction.response.send_message("Поставка одобрена.", ephemeral=True)

    @discord.ui.button(label="❌", style=discord.ButtonStyle.danger, custom_id="sup_deny")
    async def deny(self, interaction, _):
        if not await self._common(interaction):
            return
        await mark_decided(interaction, "❌")
        await interaction.response.send_message("Поставка отклонена.", ephemeral=True)

# ==================== ОТПУСК ====================
class VacationModal(BaseModal):
    def __init__(self):
        super().__init__(title="Запрос отпуска")
        self.add_item(ui.TextInput(label="На какое время отпуск", max_length=64,
                                   placeholder="с 01.01.2026 до 01.02.2026"))
        self.add_item(ui.TextInput(label="Причина", style=discord.TextStyle.paragraph, max_length=200))

    async def on_submit(self, interaction):
        user = interaction.user
        emb = discord.Embed(
            title="🏖 Запрос отпуска",
            description=f"Запрос отпуска от {user.mention}",
            color=discord.Color.gold(),
            timestamp=datetime.now(MSK),
        )
        emb.set_author(name=user.display_name, icon_url=user.display_avatar.url)
        emb.add_field(name="Имя Фамилия", value=get_saved_name(user.id) or clean_name(user), inline=False)
        emb.add_field(name="Статик", value=get_static(user.id), inline=False)
        emb.add_field(name="Отпуск", value=self.children[0].value, inline=False)
        emb.add_field(name="Причина", value=self.children[1].value, inline=False)
        emb.set_footer(text=f"ID заявителя: {user.id} • Тип: ОТПУСК")
        await interaction.response.send_message("Запрос отправлен!", ephemeral=True)
        await interaction.channel.send(f"{user.mention}", embed=emb, view=VacationDecideView())
        asyncio.create_task(post_panel(interaction.channel, "vacation", VACATION_PANEL_EMBED, VacationPanelView()))

class VacationPanelView(BaseView):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Запросить отпуск", style=discord.ButtonStyle.primary,
                       emoji="🏖", custom_id="vac_request_btn")
    async def request(self, interaction, _):
        await interaction.response.send_modal(VacationModal())

class VacationDecideView(BaseView):
    def __init__(self):
        super().__init__(timeout=None)

    async def _common(self, interaction):
        if not await staff_check(interaction):
            return False
        applicant_id, _, _ = parse_footer(interaction.message)
        if applicant_id is None:
            await interaction.response.send_message("Не удалось разобрать запрос.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Одобрить", style=discord.ButtonStyle.success, emoji="✅", custom_id="vac_approve")
    async def approve(self, interaction, _):
        if not await self._common(interaction):
            return
        applicant_id, _, _ = parse_footer(interaction.message)
        member = interaction.guild.get_member(applicant_id) or await interaction.guild.fetch_member(applicant_id)
        name = get_saved_name(applicant_id) or clean_name(member)
        await batch_edit(member, nick=f"Отпуск | {name}")
        await mark_decided(interaction, "✅")
        await interaction.response.send_message(f"Отпуск одобрен: {member.mention}", ephemeral=True)

    @discord.ui.button(label="Отказать", style=discord.ButtonStyle.danger, emoji="❌", custom_id="vac_deny")
    async def deny(self, interaction, _):
        if not await self._common(interaction):
            return
        await mark_decided(interaction, "❌")
        await interaction.response.send_message("Отпуск отклонён.", ephemeral=True)

# ==================== РАПОРТА — УВОЛЬНЕНИЕ ====================
class DismissalModal(BaseModal):
    def __init__(self):
        super().__init__(title="Рапорт на увольнение")
        self.reason = ui.TextInput(label="Причина", max_length=100, default="ПСЖ")
        self.add_item(self.reason)

    async def on_submit(self, interaction):
        user = interaction.user
        emb = discord.Embed(
            title="🚪 Рапорт на увольнение",
            description=f"Рапорт от {user.mention}",
            color=discord.Color.red(),
            timestamp=datetime.now(MSK),
        )
        emb.set_author(name=user.display_name, icon_url=user.display_avatar.url)
        emb.add_field(name="Имя Фамилия", value=get_saved_name(user.id) or clean_name(user), inline=False)
        emb.add_field(name="Номер паспорта (статик)", value=get_static(user.id), inline=False)
        emb.add_field(name="Звание", value=current_rank(user) or "—", inline=False)
        emb.add_field(name="Дата", value=now_date(), inline=False)
        emb.add_field(name="Причина", value=self.reason.value, inline=False)
        emb.set_footer(text=f"ID заявителя: {user.id} • Тип: УВОЛЬНЕНИЕ")
        await interaction.response.send_message("Рапорт отправлен!", ephemeral=True)
        await interaction.channel.send(f"{user.mention}", embed=emb, view=DismissalDecideView())
        asyncio.create_task(post_panel(interaction.channel, "dismissal", DISMISSAL_PANEL_EMBED, DismissalPanelView()))

class DismissalPanelView(BaseView):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Уволиться", style=discord.ButtonStyle.danger,
                       emoji="🚪", custom_id="dis_request_btn")
    async def request(self, interaction, _):
        await interaction.response.send_modal(DismissalModal())

class DismissalDecideView(BaseView):
    def __init__(self):
        super().__init__(timeout=None)

    async def _common(self, interaction):
        if not await staff_check(interaction):
            return False
        applicant_id, _, _ = parse_footer(interaction.message)
        if applicant_id is None:
            await interaction.response.send_message("Не удалось разобрать рапорт.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Одобрить", style=discord.ButtonStyle.success, emoji="✅", custom_id="dis_approve")
    async def approve(self, interaction, _):
        if not await self._common(interaction):
            return
        applicant_id, _, emb = parse_footer(interaction.message)
        member = interaction.guild.get_member(applicant_id) or await interaction.guild.fetch_member(applicant_id)
        rank_now = current_rank(member)
        reason = get_field(emb, "Причина") or "—"
        blacklist = rank_now in BLACKLIST_RANKS

        remove = [r for r in member.roles if not r.managed and r != interaction.guild.default_role]
        name = get_saved_name(applicant_id) or clean_name(member)
        nick = f"Уволен + ЧС | {name}" if blacklist else f"Уволен | {name}"
        await batch_edit(member, remove=remove, nick=nick, reason=f"Увольнение: {interaction.user}")

        asyncio.create_task(audit_send(interaction.guild, "УВОЛЬНЕНИЕ", interaction.user, member,
                                       f"{interaction.user.mention} уволил {member.mention}",
                                       get_static(applicant_id), reason,
                                       extra_fields=[("Тип", "Рапорт (ПСЖ)")] +
                                                    ([("Чёрный список", "Занесён на 14 дней за непрохождение академии")]
                                                     if blacklist else [])))
        if blacklist:
            asyncio.create_task(blacklist_send(interaction.guild, name, get_static(applicant_id)))

        await mark_decided(interaction, "✅")
        await interaction.response.send_message(f"Уволен: {member.mention}", ephemeral=True)

    @discord.ui.button(label="Отказать", style=discord.ButtonStyle.danger, emoji="❌", custom_id="dis_deny")
    async def deny(self, interaction, _):
        if not await self._common(interaction):
            return
        await mark_decided(interaction, "❌")
        await interaction.response.send_message("Рапорт отклонён.", ephemeral=True)

# ==================== ЗАПРОС СКЛАДА (2 ШАГА БЕЗ ЦЕПИ МОДАЛОК) ====================
class WarehouseModal1(BaseModal):
    def __init__(self):
        super().__init__(title="Запрос склада — часть 1 из 2")
        self.add_item(ui.TextInput(label="Аптечки", max_length=100, required=False, placeholder="кол-во или —"))
        self.add_item(ui.TextInput(label="Сотики", max_length=100, required=False, placeholder="кол-во или —"))
        self.add_item(ui.TextInput(label="Оружие", max_length=100, required=False, placeholder="кол-во или —"))
        self.add_item(ui.TextInput(label="Материалы", max_length=100, required=False, placeholder="кол-во или —"))
        self.add_item(ui.TextInput(label="Обезбол", max_length=100, required=False, placeholder="кол-во или —"))

    async def on_submit(self, interaction):
        wh_temp[interaction.user.id] = {
            "Аптечки": self.children[0].value,
            "Сотики": self.children[1].value,
            "Оружие": self.children[2].value,
            "Материалы": self.children[3].value,
            "Обезбол": self.children[4].value,
        }
        await interaction.response.send_message(
            "Часть 1 сохранена! Нажми кнопку, чтобы заполнить часть 2 (Дефики, Другое).",
            ephemeral=True, view=WarehouseStep2View())

class WarehouseStep2View(BaseView):
    def __init__(self):
        super().__init__(timeout=300)  # временная вьюха — НЕ регистрируется в add_view

    @discord.ui.button(label="Заполнить часть 2", style=discord.ButtonStyle.primary,
                       emoji="➡️", custom_id="wh_step2_btn")
    async def step2(self, interaction, _):
        await interaction.response.send_modal(WarehouseModal2())

class WarehouseModal2(BaseModal):
    def __init__(self):
        super().__init__(title="Запрос склада — часть 2 из 2")
        self.add_item(ui.TextInput(label="Дефики", max_length=100, required=False, placeholder="кол-во или —"))
        self.add_item(ui.TextInput(label="Другое", style=discord.TextStyle.paragraph,
                                   max_length=200, required=False))

    async def on_submit(self, interaction):
        vals = wh_temp.pop(interaction.user.id, None)
        if not vals:
            return await interaction.response.send_message(
                "Данные первой части не найдены — начни заново с кнопки «Запросить склад».",
                ephemeral=True)
        vals["Дефики"] = self.children[0].value
        vals["Другое"] = self.children[1].value
        user = interaction.user
        emb = discord.Embed(
            title="🎒 Запрос склада",
            description=f"Запрос склада от {user.mention}",
            color=discord.Color.orange(),
            timestamp=datetime.now(MSK),
        )
        emb.set_author(name=user.display_name, icon_url=user.display_avatar.url)
        for name, value in vals.items():
            emb.add_field(name=name, value=value or "—", inline=True)
        emb.set_footer(text=f"ID заявителя: {user.id} • Тип: СКЛАД")
        await interaction.response.send_message("Запрос отправлен!", ephemeral=True)
        await interaction.channel.send(f"{user.mention}", embed=emb, view=WarehouseDecideView())
        asyncio.create_task(post_panel(interaction.channel, "warehouse", WAREHOUSE_PANEL_EMBED, WarehousePanelView()))

class WarehousePanelView(BaseView):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Запросить склад", style=discord.ButtonStyle.primary,
                       emoji="🪓", custom_id="wh_request_btn")
    async def request(self, interaction, _):
        await interaction.response.send_modal(WarehouseModal1())

class WarehouseDecideView(BaseView):
    def __init__(self):
        super().__init__(timeout=None)

    async def _common(self, interaction):
        if not await staff_check(interaction):
            return False
        applicant_id, _, _ = parse_footer(interaction.message)
        if applicant_id is None:
            await interaction.response.send_message("Не удалось разобрать запрос.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Одобрить", style=discord.ButtonStyle.success, emoji="✅", custom_id="wh_approve")
    async def approve(self, interaction, _):
        if not await self._common(interaction):
            return
        applicant_id, _, emb = parse_footer(interaction.message)
        member = interaction.guild.get_member(applicant_id) or await interaction.guild.fetch_member(applicant_id)
        ch = find_channel(interaction.guild, "аудит склад")
        if ch:
            items = "\n".join(f"**{f.name}:** {f.value}" for f in emb.fields)
            aemb = discord.Embed(
                title="🪓 ВЫДАЧА СО СКЛАДА",
                description=f"{interaction.user.mention} (`{get_static(interaction.user.id)}`) "
                            f"выдал {member.mention} (`{get_static(applicant_id)}`):",
                color=discord.Color.orange(),
                timestamp=datetime.now(MSK),
            )
            aemb.add_field(name="Выдано", value=items, inline=False)
            aemb.set_footer(text="Аудит склада • ВС РФ")
            await ch.send(embed=aemb)
        await mark_decided(interaction, "✅")
        await interaction.response.send_message("Запрос одобрен, аудит записан.", ephemeral=True)

    @discord.ui.button(label="Отказать", style=discord.ButtonStyle.danger, emoji="❌", custom_id="wh_deny")
    async def deny(self, interaction, _):
        if not await self._common(interaction):
            return
        await mark_decided(interaction, "❌")
        await interaction.response.send_message("Запрос отклонён.", ephemeral=True)

# ==================== КОМАНДЫ ====================
@bot.tree.command(name="панель", description="Отправить панель получения роли")
@app_commands.checks.has_permissions(administrator=True)
async def send_panel(interaction: discord.Interaction):
    await interaction.response.send_message("Панель отправлена.", ephemeral=True)
    await post_panel(interaction.channel, "roles", PANEL_EMBED, PanelView())

# ==================== СТАРТ ====================
PANEL_DEFS = [
    ("roles",     ("получение роли", "получение", "роли"),   PANEL_EMBED,          PanelView),
    ("supply",    ("запросы поставок", "поставок"),          SUPPLY_PANEL_EMBED,   SupplyPanelView),
    ("vacation",  ("оос отпуск", "отпуск"),                  VACATION_PANEL_EMBED, VacationPanelView),
    ("dismissal", ("рапорта увольнение", "увольнение"),      DISMISSAL_PANEL_EMBED, DismissalPanelView),
    ("warehouse", ("запрос склада", "запрос склад"),         WAREHOUSE_PANEL_EMBED, WarehousePanelView),
]

@bot.event
async def on_ready():
    guild = bot.get_guild(GUILD_ID)
    if guild:
        for key, keywords, embed, view in PANEL_DEFS:
            ch = find_channel(guild, *keywords)
            if ch:
                asyncio.create_task(post_panel(ch, key, embed, view()))
    print(f"Бот запущен: {bot.user}")

bot.run(TOKEN)