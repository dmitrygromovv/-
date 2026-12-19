# -*- coding: utf-8 -*-
# pip install -U discord.py

import discord
import os
import time
from utils import storage
from utils import logger as logger_module
from utils import helpers
from cogs.base import BaseView
from cogs import applications

from cogs.applications import (
    ApplicantModal,
    VSRFModal,
    UKMBModal,
    SupplyModal,
    GovModal,
)
from cogs import approvals
from cogs.approvals import ApproveView
from cogs import personnel
from cogs.personnel import PersonalCaseView
from cogs import supply
from cogs.supply import SupplyPanelView, SupplyDecideView
from cogs import vacation
from cogs.vacation import (
    VacationModal,
    VacationPanelView,
    VacationDecideView,
)
from cogs import dismissal
from cogs.dismissal import (
    DismissalModal,
    DismissalPanelView,
    DismissalDecideView,
)
from cogs import warehouse
from cogs.warehouse import (
    WarehouseModal1,
    WarehouseStep2View,
    WarehouseModal2,
    WarehousePanelView,
    WarehouseDecideView,
)
from dotenv import load_dotenv
from discord import app_commands, ui
from discord.ext import commands, tasks
import json, os, re, asyncio
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
from datetime import datetime, timezone, timedelta

# ==================== НАСТРОЙКИ ====================
load_dotenv()

TOKEN = os.getenv("DISCORD_TOKEN", "").strip()
GUILD_ID_RAW = os.getenv("GUILD_ID", "").strip()
DATA_FILE = os.getenv("DATA_FILE", "data.json").strip() or "data.json"

if not TOKEN:
    raise RuntimeError("Не задан DISCORD_TOKEN. Проверь файл .env.")

if not GUILD_ID_RAW.isdigit():
    raise RuntimeError("Не задан корректный GUILD_ID. Проверь файл .env.")

GUILD_ID = int(GUILD_ID_RAW)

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
BLACKLIST_DURATION_DAYS = 14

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
intents.message_content = True

class VsrfBot(commands.Bot):
    async def setup_hook(self):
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

        guild = discord.Object(id=GUILD_ID)
        synced = await self.tree.sync(guild=guild)

        logger.info(
            "Команды сервера синхронизированы: %s",
            [command.name for command in synced]
        )


bot = VsrfBot(command_prefix="!", intents=intents)


# ==================== ЗАЩИТА КОМАНД ОТ СПАМА ====================

COMMAND_COOLDOWN = 5

command_cooldowns = {}

@bot.check
async def global_command_cooldown(ctx):
    user_id = ctx.author.id
    now = time.monotonic()

    last_command = command_cooldowns.get(user_id, 0)
    remaining = COMMAND_COOLDOWN - (now - last_command)

    if remaining > 0:
        raise commands.CommandOnCooldown(
            commands.Cooldown(1, COMMAND_COOLDOWN),
            remaining
        )

    command_cooldowns[user_id] = now
    return True


# ==================== ЗАЩИТА ОТ ПАДЕНИЙ И СПАМА ====================


# Интервал между повторными нажатиями одной кнопки
BUTTON_COOLDOWN = 3

# Время последнего нажатия: пользователь + кнопка
button_cooldowns = {}

@bot.tree.error
async def on_app_command_error(interaction, error):
    if isinstance(error, discord.NotFound) and getattr(error, "code", None) == 10062:
        return

    logger.exception("Ошибка в команде")

def save_data(d):
    storage.save_data(d)

logger = logger_module.setup_logger()

storage.configure_storage(DATA_FILE, logger)
data = storage.load_data()
data.setdefault("statics", {})
data.setdefault("panels", {})
data.setdefault("join_dates", {})
def get_saved_name(user_id: int):
    return helpers.get_saved_name(data, user_id)


def get_static(user_id: int):
    return helpers.get_static(data, user_id)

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

# ==================== ЧЁРНЫЙ СПИСОК ====================

def add_to_blacklist(user_id: int):
    """Сохраняет дату окончания ЧС на 14 дней."""
    expires_at = datetime.now(timezone.utc) + timedelta(
        days=BLACKLIST_DURATION_DAYS
    )

    data.setdefault("blacklist", {})
    data["blacklist"][str(user_id)] = {
        "expires_at": expires_at.isoformat()
    }

    save_data(data)


def remove_from_blacklist(user_id: int):
    """Удаляет пользователя из ЧС."""
    data.setdefault("blacklist", {})
    data["blacklist"].pop(str(user_id), None)
    save_data(data)


def is_blacklisted(user_id: int) -> bool:
    """Проверяет, действует ли ЧС."""
    entry = data.setdefault("blacklist", {}).get(str(user_id))

    if not entry:
        return False

    expires_at = datetime.fromisoformat(entry["expires_at"])

    if datetime.now(timezone.utc) >= expires_at:
        remove_from_blacklist(user_id)
        return False

    return True

def get_field(embed, name):
    for field in embed.fields:
        if field.name == name:
            return field.value
    return None


def get_org(user_id):
    entry = data.setdefault("statics", {}).get(str(user_id), {})
    return entry.get("org", "—")


def is_rank_role(role):
    return role.name in RANKS


def current_rank_idx(member):
    for index, rank_name in enumerate(RANKS):
        if any(
            role.name == rank_name
            for role in member.roles
        ):
            return index
    return len(RANKS)


def current_rank(member):
    index = current_rank_idx(member)
    return RANKS[index] if index < len(RANKS) else "Без звания"


def current_unit_role(member):
    for unit_name in UNITS:
        role = find_role(member.guild, unit_name)
        if role and role in member.roles:
            return unit_name
    return None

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

def clean_name(member):
    name = member.nick or member.name

    if " | " in name:
        name = name.split(" | ", 1)[1]

    return name.strip()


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


# ==================== КОМАНДЫ ====================
@bot.tree.context_menu(
    name="Личное дело",
    guild=discord.Object(id=GUILD_ID)
)
async def personal_case(
    interaction: discord.Interaction,
    member: discord.Member
):
    await personnel.personal_case_impl(interaction, member)
@bot.tree.command(name="панель", description="Отправить панель получения роли")
@app_commands.checks.has_permissions(administrator=True)
@app_commands.checks.cooldown(1, 5.0)
async def send_panel(interaction: discord.Interaction):
    await interaction.response.send_message(
        "Панель отправлена.",
        ephemeral=True
    )
    await post_panel(
        interaction.channel,
        "roles",
        PANEL_EMBED,
        PanelView()
    )


@send_panel.error
async def send_panel_error(
    interaction: discord.Interaction,
    error: app_commands.AppCommandError
):
    if isinstance(error, app_commands.CommandOnCooldown):
        message = f"Не так быстро! Попробуй снова через {error.retry_after:.1f} сек."
    elif isinstance(error, app_commands.MissingPermissions):
        message = "У тебя нет прав администратора для этой команды."
    else:
        logger.exception("Ошибка команды /панель")
        message = "Произошла ошибка при выполнении команды."

    if interaction.response.is_done():
        await interaction.followup.send(message, ephemeral=True)
    else:
        await interaction.response.send_message(message, ephemeral=True)

# ==================== СТАРТ ====================
PANEL_DEFS = [
    ("roles",     ("получение роли", "получение", "роли"),   PANEL_EMBED,          PanelView),
    ("supply",    ("запросы поставок", "поставок"),          SUPPLY_PANEL_EMBED,   SupplyPanelView),
    ("vacation",  ("оос отпуск", "отпуск"),                  VACATION_PANEL_EMBED, VacationPanelView),
    ("dismissal", ("рапорта увольнение", "увольнение"),      DISMISSAL_PANEL_EMBED, DismissalPanelView),
    ("warehouse", ("запрос склада", "запрос склад"),         WAREHOUSE_PANEL_EMBED, WarehousePanelView),
]



# ==================== АВТОМАТИЧЕСКОЕ СНЯТИЕ ЧС ====================

@tasks.loop(minutes=5)
async def check_blacklist_expiration():
    guild = bot.get_guild(GUILD_ID)

    if guild is None:
        return

    blacklist = data.setdefault("blacklist", {})

    now = datetime.now(timezone.utc)
    expired_users = []

    for user_id, entry in list(blacklist.items()):
        try:
            expires_at = datetime.fromisoformat(entry["expires_at"])

            if expires_at.tzinfo is None:
                expires_at = expires_at.replace(tzinfo=timezone.utc)

            if now >= expires_at:
                expired_users.append(user_id)

        except (ValueError, KeyError, TypeError):
         logger.warning("Некорректная запись ЧС для пользователя %s", user_id)

    for user_id in expired_users:
        member = guild.get_member(int(user_id))

        if member is None:
            try:
                member = await guild.fetch_member(int(user_id))
            except discord.NotFound:
                # Пользователь покинул сервер — запись можно закрыть.
                blacklist.pop(user_id, None)
                save_data(data)
                continue
            except discord.HTTPException as error:
                logger.warning(
                    "Не удалось получить участника %s: %s",
                    user_id,
                    error
                )
                continue

        try:
            name = get_saved_name(int(user_id))

            if not name:
                name = clean_name(member)

            await member.edit(
                nick=f"Уволен | {name}",
                reason="Истёк срок ЧС — 14 дней"
            )

            blacklist.pop(user_id, None)
            save_data(data)

            logger.info("Срок ЧС истёк: %s", user_id)

        except discord.HTTPException as error:
            logger.warning(
                "Не удалось снять ЧС с %s: %s",
                user_id,
                error
            )


@check_blacklist_expiration.before_loop
async def before_blacklist_check():
    await bot.wait_until_ready()


@bot.event
async def on_ready():
    logger.info("Начинается on_ready")
    guild = bot.get_guild(GUILD_ID)

    logger.info("Бот запущен: %s", bot.user)

    if guild:
        for key, keywords, embed, view in PANEL_DEFS:
            ch = find_channel(guild, *keywords)
            if ch:
                asyncio.create_task(post_panel(ch, key, embed, view()))

        # Проверяем ЧС при запуске бота
        if not check_blacklist_expiration.is_running():
            check_blacklist_expiration.start()
            logger.info("on_ready полностью завершён")

applications.configure_applications(
    data=data,
    save_data=save_data,
    approve_view=ApproveView,
    post_panel=post_panel,
    panel_embed=PANEL_EMBED,
    panel_view=PanelView,
)

approvals.configure_approvals(
    data=data,
    save_data=save_data,
    has_staff=has_staff,
    get_field=get_field,
    find_role=find_role,
    batch_edit=batch_edit,
    now_date=now_date,
    audit_send=audit_send,
)

personnel.configure_personnel(
    data=data,
    save_data=save_data,
    clean_name=clean_name,
    has_staff=has_staff,
    ranks=RANKS,
    current_rank_idx=current_rank_idx,
    set_rank=set_rank,
    audit_send=audit_send,
    get_static=get_static,
    current_rank=current_rank,
    blacklist_ranks=BLACKLIST_RANKS,
    get_saved_name=get_saved_name,
    batch_edit=batch_edit,
    add_to_blacklist=add_to_blacklist,
    blacklist_send=blacklist_send,
    find_role=find_role,
    units=UNITS,
    current_unit_role=current_unit_role,
    unit_nick=unit_nick,
)
supply.configure_supply(
    get_org=get_org,
    post_panel=post_panel,
    supply_panel_embed=SUPPLY_PANEL_EMBED,
    staff_check=staff_check,
    parse_footer=parse_footer,
    mark_decided=mark_decided,
    msk=MSK,
)
vacation.configure_vacation(
    get_saved_name=get_saved_name,
    clean_name=clean_name,
    get_static=get_static,
    post_panel=post_panel,
    vacation_panel_embed=VACATION_PANEL_EMBED,
    staff_check=staff_check,
    parse_footer=parse_footer,
    batch_edit=batch_edit,
    mark_decided=mark_decided,
    msk=MSK,
)
dismissal.configure_dismissal(
    get_saved_name=get_saved_name,
    clean_name=clean_name,
    get_static=get_static,
    current_rank=current_rank,
    now_date=now_date,
    post_panel=post_panel,
    dismissal_panel_embed=DISMISSAL_PANEL_EMBED,
    staff_check=staff_check,
    parse_footer=parse_footer,
    get_field=get_field,
    blacklist_ranks=BLACKLIST_RANKS,
    batch_edit=batch_edit,
    audit_send=audit_send,
    add_to_blacklist=add_to_blacklist,
    blacklist_send=blacklist_send,
    mark_decided=mark_decided,
    msk=MSK,
)
warehouse.configure_warehouse(
    wh_temp=wh_temp,
    post_panel=post_panel,
    warehouse_panel_embed=WAREHOUSE_PANEL_EMBED,
    staff_check=staff_check,
    parse_footer=parse_footer,
    find_channel=find_channel,
    get_static=get_static,
    mark_decided=mark_decided,
    msk=MSK,
)

bot.run(TOKEN)