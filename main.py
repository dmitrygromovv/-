# -*- coding: utf-8 -*-

import os
import re
import asyncio
import logging
from datetime import datetime, timezone, timedelta

import discord
from discord import app_commands
from discord.ext import commands, tasks
from dotenv import load_dotenv

from utils import storage
from utils import logger as logger_module
from utils import helpers

from cogs.base import BaseView
from cogs import applications, approvals, personnel, supply, vacation, dismissal, warehouse

from cogs.approvals import ApproveView
from cogs.personnel import PersonalCaseView
from cogs.supply import SupplyPanelView, SupplyDecideView
from cogs.vacation import VacationPanelView, VacationDecideView
from cogs.dismissal import DismissalPanelView, DismissalDecideView
from cogs.warehouse import WarehousePanelView, WarehouseDecideView


# ============================================================
# НАСТРОЙКИ
# ============================================================

load_dotenv()

TOKEN = os.getenv("DISCORD_TOKEN", "").strip()
GUILD_ID_RAW = os.getenv("GUILD_ID", "").strip()
DATA_FILE = os.getenv("DATA_FILE", "data.json").strip() or "data.json"

if not TOKEN:
    raise RuntimeError("Не задан DISCORD_TOKEN. Проверь файл .env.")

if not GUILD_ID_RAW.isdigit():
    raise RuntimeError("Не задан корректный GUILD_ID. Проверь файл .env.")

GUILD_ID = int(GUILD_ID_RAW)

MSK = timezone(timedelta(hours=3))

logger = logger_module.setup_logger()
storage.configure_storage(DATA_FILE, logger)


# ============================================================
# ЗАГРУЗКА И ПРОВЕРКА ДАННЫХ
# ============================================================

data = storage.load_data()

if not isinstance(data, dict):
    logger.critical("Файл данных повреждён или имеет неверный формат.")
    data = {}

DATA_SECTIONS = (
    "statics",
    "panels",
    "panel_channels",
    "join_dates",
    "blacklist",
    "supply_requests",
    "supply_decisions",
)

for section in DATA_SECTIONS:
    if not isinstance(data.get(section), dict):
        logger.warning(
            "Раздел data.json '%s' восстановлен.",
            section,
        )
        data[section] = {}

try:
    storage.save_data(data)
except Exception:
    logger.exception("Не удалось сохранить восстановленную структуру data.json.")


STAFF_ROLE = "Штаб бригады"

BLACKLIST_RANKS = (
    "Рядовой",
    "Ефрейтор",
    "Младший сержант",
)

BLACKLIST_DURATION_DAYS = 14


# ============================================================
# ID РОЛЕЙ
# ============================================================

ROLE_IDS = {
    "штаб бригады": 1579965755875790962,

    "военная полиция": 1579965779955417149,
    "отдел кадров": 1579965782119416049,
    "батальон специального назначения ссо": 1579965783411396671,
    "отдельный батальон снабжения": 1579965784724087005,
    "учебный батальон": 1579965785814736936,
    "медицинская служба": 1579965786792001610,
    "академия уб": 1579965789375827999,
    "курсант укмб": 1579965790139056153,

    "дисциплинарные взыскания": 1579965759399010314,
    "военнослужащий": 1579965803493728410,
    "должность": 1579965806119485702,
    "гости": 1579965854567899177,
    "доступ к поставкам": 1579965857780604969,
    "государственный сотрудник": 1579965887455166474,
    "руководитель структуры": 1579965886113255525,

    "подразделение": 1579965775924695160,
    "звание": 1579965889476960307,
}


# ============================================================
# ID ЗВАНИЙ
# Порядок: от старшего к младшему.
# ============================================================

RANK_IDS = {
    "Генерал армии": 1579965891788148926,
    "Генерал-полковник": 1579965893570723911,
    "Генерал-лейтенант": 1579965895856488589,
    "Генерал-майор": 1579965898448699463,
    "Полковник": 1579965900243869826,
    "Подполковник": 1579965903162843296,
    "Майор": 1579965905079763095,
    "Капитан": 1579965906493378760,
    "Старший лейтенант": 1579965907894141090,
    "Лейтенант": 1579965909684986047,
    "Младший лейтенант": 1579965910784016527,
    "Старший прапорщик": 1579965913078304960,
    "Прапорщик": 1579965914957226175,
    "Старшина": 1579967749529018478,
    "Старший сержант": 1579970487390576730,
    "Сержант": 1579970644668579880,
    "Младший сержант": 1579970717246689291,
    "Ефрейтор": 1579970723542335588,
    "Рядовой": 1579970726499328061,
}

RANKS = list(RANK_IDS.keys())


# ============================================================
# ПОДРАЗДЕЛЕНИЯ
# ============================================================

UNITS = {
    "военная полиция": "ВП",
    "отдел кадров": "ОК",
    "батальон специального назначения ссо": "ССО",
    "батальон снабжения": "ОБС",
    "учебный батальон": "УБ",
    "медицинская": "МС",
    "академия": "А",
    "курсант укмб": "УКМБ",
    "временно без подразделения": "ВБП",
}

UNIT_ROLE_ALIASES = {
    "военная полиция": "военная полиция",
    "отдел кадров": "отдел кадров",
    "батальон специального назначения ссо":
        "батальон специального назначения ссо",
    "батальон снабжения": "отдельный батальон снабжения",
    "отдельный батальон снабжения": "отдельный батальон снабжения",
    "учебный батальон": "учебный батальон",
    "медицинская": "медицинская служба",
    "медицинская служба": "медицинская служба",
    "академия": "академия уб",
    "академия уб": "академия уб",
    "курсант укмб": "курсант укмб",
}


# ============================================================
# ID КАНАЛОВ
# ============================================================

CHANNEL_IDS = {
    "кадровый аудит": 1579974520624906291,
    "черный список": 1579974540413370478,
    "аудит склада": 1579974550181912659,
    "поставок": 1579974470657900674,
}


# ============================================================
# БОТ
# ============================================================

intents = discord.Intents.default()
intents.members = True
intents.message_content = False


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
            [command.name for command in synced],
        )


bot = VsrfBot(
    command_prefix=commands.when_mentioned,
    intents=intents,
)


# ============================================================
# ДАННЫЕ
# ============================================================

def save_data(d):
    if not isinstance(d, dict):
        raise TypeError("Ожидался словарь данных.")

    storage.save_data(d)


def get_saved_name(user_id: int):
    return helpers.get_saved_name(data, user_id)


def get_static(user_id: int):
    return helpers.get_static(data, user_id)


wh_temp = {}


# ============================================================
# ХЕЛПЕРЫ
# ============================================================

def clean(s: str) -> str:
    s = str(s).lower().replace("ё", "е")
    s = re.sub(r"[^a-zа-я0-9 ]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def find_role(guild, *keywords):
    if guild is None:
        return None

    for keyword in keywords:
        key = clean(keyword)

        for rank_name, role_id in RANK_IDS.items():
            if clean(rank_name) == key:
                role = guild.get_role(role_id)
                if role is not None:
                    return role

        role_id = ROLE_IDS.get(key)

        if role_id is None:
            role_key = UNIT_ROLE_ALIASES.get(key)
            if role_key:
                role_id = ROLE_IDS.get(role_key)

        if role_id is not None:
            role = guild.get_role(role_id)
            if role is not None:
                return role

        for role in guild.roles:
            if not role.managed and clean(role.name) == key:
                return role

    return None


def find_channel(guild, *keywords):
    if guild is None:
        return None

    for keyword in keywords:
        key = clean(keyword)

        channel_id = CHANNEL_IDS.get(key)

        if channel_id is not None:
            channel = guild.get_channel(channel_id)
            if channel is not None:
                return channel

        for channel in guild.text_channels:
            if clean(channel.name) == key:
                return channel

    return None


def has_staff(interaction) -> bool:
    if interaction.guild is None:
        return False

    role = interaction.guild.get_role(
        ROLE_IDS["штаб бригады"]
    )

    if role is None:
        logger.error("Не найдена роль штаба с ID из конфигурации.")
        return False

    return role in interaction.user.roles


def now_date():
    return datetime.now(MSK).strftime("%d.%m.%Y")


def get_field(embed, name):
    for field in embed.fields:
        if field.name == name:
            return field.value
    return None


def get_org(user_id):
    statics = data.get("statics")

    if not isinstance(statics, dict):
        logger.error("Раздел statics повреждён.")
        return "—"

    entry = statics.get(str(user_id))

    if not isinstance(entry, dict):
        return "—"

    organization = entry.get("org")

    if not isinstance(organization, str):
        return "—"

    organization = organization.strip()
    return organization if organization else "—"


# ============================================================
# ЧЁРНЫЙ СПИСОК
# ============================================================

def add_to_blacklist(user_id: int):
    if not isinstance(data.get("blacklist"), dict):
        data["blacklist"] = {}

    expires_at = datetime.now(timezone.utc) + timedelta(
        days=BLACKLIST_DURATION_DAYS
    )

    data["blacklist"][str(user_id)] = {
        "expires_at": expires_at.isoformat(),
    }

    save_data(data)
    return True


def remove_from_blacklist(user_id: int):
    if not isinstance(data.get("blacklist"), dict):
        data["blacklist"] = {}

    data["blacklist"].pop(str(user_id), None)
    save_data(data)


def is_blacklisted(user_id: int) -> bool:
    blacklist = data.get("blacklist")

    if not isinstance(blacklist, dict):
        logger.error("Раздел blacklist повреждён.")
        return True

    entry = blacklist.get(str(user_id))

    if not entry:
        return False

    try:
        if not isinstance(entry, dict):
            raise TypeError("Некорректная запись чёрного списка.")

        expires_at = datetime.fromisoformat(entry["expires_at"])

        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)

        if datetime.now(timezone.utc) >= expires_at:
            remove_from_blacklist(user_id)
            return False

        return True

    except (ValueError, KeyError, TypeError):
        logger.warning(
            "Некорректная запись ЧС пользователя %s",
            user_id,
        )
        return True


# ============================================================
# ЗВАНИЯ И ПОДРАЗДЕЛЕНИЯ
# ============================================================

def is_rank_role(role):
    return any(
        role.id == role_id
        for role_id in RANK_IDS.values()
    )


def current_rank_idx(member):
    member_role_ids = {role.id for role in member.roles}

    for index, role_id in enumerate(RANK_IDS.values()):
        if role_id in member_role_ids:
            return index

    return len(RANKS)


def current_rank(member):
    index = current_rank_idx(member)
    return RANKS[index] if index < len(RANKS) else "Без звания"


def current_unit_role(member):
    member_role_ids = {role.id for role in member.roles}

    for unit_name in UNITS:
        normalized_name = clean(unit_name)
        role_key = UNIT_ROLE_ALIASES.get(
            normalized_name,
            normalized_name,
        )
        role_id = ROLE_IDS.get(role_key)

        if role_id and role_id in member_role_ids:
            return unit_name

    return None


# ============================================================
# ПАКЕТНОЕ ИЗМЕНЕНИЕ РОЛЕЙ И НИКА
# ============================================================

async def batch_edit(
    member,
    add=None,
    remove=None,
    nick=None,
    reason="",
):
    add = [role for role in (add or []) if role is not None]
    remove = [role for role in (remove or []) if role is not None]

    if nick is not None:
        nick = str(nick).strip()[:32]

    if not add and not remove and nick is None:
        return True

    roles = [
        role
        for role in member.roles
        if role not in remove
    ]

    for role in add:
        if role not in roles:
            roles.append(role)

    edit_kwargs = {"reason": reason}

    if add or remove:
        edit_kwargs["roles"] = roles

    if nick is not None:
        edit_kwargs["nick"] = nick

    try:
        await member.edit(**edit_kwargs)
        return True

    except discord.HTTPException:
        logger.exception(
            "Пакетное изменение участника %s не выполнено.",
            member.id,
        )

    roles_ok = True
    nick_ok = True

    if add or remove:
        try:
            await member.edit(
                roles=roles,
                reason=reason,
            )
        except discord.HTTPException:
            roles_ok = False
            logger.exception(
                "Не удалось изменить роли участника %s.",
                member.id,
            )

    if nick is not None:
        try:
            await member.edit(
                nick=nick,
                reason=reason,
            )
        except discord.HTTPException:
            nick_ok = False
            logger.exception(
                "Не удалось изменить ник участника %s.",
                member.id,
            )

    return roles_ok and nick_ok


async def set_rank(member, rank_name, reason):
    new_role_id = RANK_IDS.get(rank_name)

    if new_role_id is None:
        raise RuntimeError(f"Неизвестное звание: {rank_name}")

    new_role = member.guild.get_role(new_role_id)

    if new_role is None:
        raise RuntimeError(
            f"Роль звания «{rank_name}» не найдена на сервере."
        )

    old_roles = [
        role
        for role in member.roles
        if is_rank_role(role) and role != new_role
    ]

    success = await batch_edit(
        member,
        add=[new_role],
        remove=old_roles,
        reason=reason,
    )

    if not success:
        raise RuntimeError(
            f"Discord не смог изменить звание участника {member.id}."
        )


def clean_name(member):
    name = member.nick or member.name

    if " | " in name:
        name = name.split(" | ", 1)[1]

    return name.strip()


def unit_nick(member, unit_key):
    prefix = UNITS[unit_key]
    name = clean_name(member)

    if prefix == "ССО":
        return f"ССО | {name}"[:32]

    return f"{prefix} | {name}"[:32]


async def staff_check(interaction) -> bool:
    if not has_staff(interaction):
        if not interaction.response.is_done():
            await interaction.response.send_message(
                "Доступно только Штабу бригады.",
                ephemeral=True,
            )
        return False

    return True


# ============================================================
# ПАНЕЛИ
# ============================================================

_panel_lock = asyncio.Lock()


async def post_panel(channel, key, embed, view):
    if channel is None:
        logger.error("Не указан канал для панели '%s'.", key)
        return None

    if not isinstance(data.get("panels"), dict):
        data["panels"] = {}

    if not isinstance(data.get("panel_channels"), dict):
        data["panel_channels"] = {}

    async with _panel_lock:
        old_id = data["panels"].get(key)
        old_channel_id = data["panel_channels"].get(key)

        if old_id:
            try:
                old_channel = None

                if old_channel_id:
                    old_channel = bot.get_channel(int(old_channel_id))

                    if old_channel is None:
                        old_channel = await bot.fetch_channel(
                            int(old_channel_id)
                        )
                else:
                    old_channel = channel

                old_message = await old_channel.fetch_message(
                    int(old_id)
                )

                await old_message.delete()

            except discord.NotFound:
                pass

            except discord.Forbidden:
                logger.error(
                    "Нет прав удалить старую панель '%s'.",
                    key,
                )
                return None

            except (discord.HTTPException, ValueError, TypeError):
                logger.exception(
                    "Ошибка удаления старой панели '%s'.",
                    key,
                )
                return None

        try:
            message = await channel.send(
                embed=embed,
                view=view,
                allowed_mentions=discord.AllowedMentions.none(),
            )

        except discord.HTTPException:
            logger.exception(
                "Не удалось опубликовать панель '%s'.",
                key,
            )
            return None

        data["panels"][key] = message.id
        data["panel_channels"][key] = channel.id

        try:
            save_data(data)
        except Exception:
            logger.exception(
                "Панель '%s' опубликована, но её ID не удалось сохранить.",
                key,
            )

        return message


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
        statics = data.get("statics")

        if not isinstance(statics, dict):
            statics = {}

        saved = statics.get(str(interaction.user.id), {})

        if not isinstance(saved, dict):
            saved = {}

        if hasattr(modal, "prefill"):
            modal.prefill(saved)

        await interaction.response.send_modal(modal)

    @discord.ui.button(
        label="ВС РФ",
        style=discord.ButtonStyle.primary,
        custom_id="panel_vsrf",
    )
    async def vsrf(self, interaction, _):
        if is_blacklisted(interaction.user.id):
            await interaction.response.send_message(
                "Ты находишься в чёрном списке и не можешь подать заявку.",
                ephemeral=True,
            )
            return

        await self._open_modal(interaction, applications.VSRFModal())

    @discord.ui.button(
        label="УКМБ",
        style=discord.ButtonStyle.primary,
        custom_id="panel_ukmb",
    )
    async def ukmb(self, interaction, _):
        if is_blacklisted(interaction.user.id):
            await interaction.response.send_message(
                "Ты находишься в чёрном списке и не можешь подать заявку.",
                ephemeral=True,
            )
            return

        await self._open_modal(interaction, applications.UKMBModal())

    @discord.ui.button(
        label="Доступ к поставкам",
        style=discord.ButtonStyle.success,
        custom_id="panel_supply",
    )
    async def supply_button(self, interaction, _):
        await self._open_modal(interaction, applications.SupplyModal())

    @discord.ui.button(
        label="Гос. сотрудник",
        style=discord.ButtonStyle.secondary,
        custom_id="panel_gov",
    )
    async def gov(self, interaction, _):
        await self._open_modal(interaction, applications.GovModal())


# ============================================================
# КАДРОВЫЙ АУДИТ
# ============================================================

def _audit_embed(
    kind: str,
    actor,
    target,
    description: str,
    static: str,
    reason: str,
    extra_fields=None,
) -> discord.Embed:

    styles = {
        "ТРУДОУСТРОЙСТВО": discord.Color.green(),
        "ПОВЫШЕНИЕ": discord.Color.gold(),
        "ПОНИЖЕНИЕ": discord.Color.orange(),
        "УВОЛЬНЕНИЕ": discord.Color.red(),
        "ПОДРАЗДЕЛЕНИЕ": discord.Color.blurple(),
    }

    icons = {
        "ТРУДОУСТРОЙСТВО": "📋",
        "ПОВЫШЕНИЕ": "⬆️",
        "ПОНИЖЕНИЕ": "⬇️",
        "УВОЛЬНЕНИЕ": "🚪",
        "ПОДРАЗДЕЛЕНИЕ": "🛡️",
    }

    embed = discord.Embed(
        title=f"{icons.get(kind, '📝')} {kind}",
        description=description,
        color=styles.get(kind, discord.Color.greyple()),
        timestamp=datetime.now(MSK),
    )

    embed.set_author(
        name=actor.display_name,
        icon_url=actor.display_avatar.url,
    )

    embed.set_thumbnail(url=target.display_avatar.url)

    embed.add_field(
        name="Статик",
        value=str(static)[:1024],
        inline=True,
    )

    embed.add_field(
        name="Дата",
        value=now_date(),
        inline=True,
    )

    embed.add_field(
        name="Причина",
        value=str(reason)[:1024],
        inline=False,
    )

    for name, value in (extra_fields or []):
        embed.add_field(
            name=str(name)[:256],
            value=str(value)[:1024],
            inline=False,
        )

    embed.set_footer(text="Кадровый аудит • ВС РФ")
    return embed


async def audit_send(
    guild,
    kind,
    actor,
    target,
    description,
    static,
    reason,
    extra_fields=None,
):
    channel = find_channel(guild, "кадровый аудит")

    if channel is None:
        logger.error("Не найден канал кадрового аудита.")
        return False

    try:
        await channel.send(
            f"{actor.mention} ➜ {target.mention}",
            embed=_audit_embed(
                kind,
                actor,
                target,
                description,
                static,
                reason,
                extra_fields,
            ),
            allowed_mentions=discord.AllowedMentions.none(),
        )
        return True

    except discord.HTTPException:
        logger.exception("Не удалось отправить запись кадрового аудита.")
        return False


async def blacklist_send(guild, name, static):
    channel = find_channel(guild, "черный список")

    if channel is None:
        logger.error("Не найден канал чёрного списка.")
        return False

    embed = discord.Embed(
        title="⛔ ЧЁРНЫЙ СПИСОК",
        description=(
            f"**{name}**, статик `{static}`, занесён в чёрный список "
            f"на 14 дней за непрохождение академии."
        ),
        color=discord.Color.dark_red(),
        timestamp=datetime.now(MSK),
    )

    embed.set_footer(text="Кадровый аудит • ВС РФ")

    try:
        await channel.send(
            embed=embed,
            allowed_mentions=discord.AllowedMentions.none(),
        )
        return True

    except discord.HTTPException:
        logger.exception("Не удалось отправить запись в чёрный список.")
        return False


# ============================================================
# ОБЩЕЕ ДЛЯ ЗАПРОСОВ
# ============================================================

def parse_footer(message):
    embed = message.embeds[0] if message.embeds else None

    if not embed or not embed.footer.text:
        return None, None, None

    match = re.search(
        r"ID заявителя: (\d+) • Тип: (.+)",
        embed.footer.text,
    )

    if not match:
        return None, None, None

    return int(match.group(1)), match.group(2), embed


_decision_locks = {}


async def mark_decided(interaction, mark):
    message = interaction.message

    if message is None:
        return False

    lock = _decision_locks.get(message.id)

    if lock is None:
        lock = asyncio.Lock()
        _decision_locks[message.id] = lock

    async with lock:
        try:
            current = await message.channel.fetch_message(message.id)

        except discord.HTTPException:
            logger.exception(
                "Не удалось получить сообщение заявки %s",
                message.id,
            )
            return False

        if not current.embeds:
            try:
                await current.edit(view=None)
                return True

            except discord.HTTPException:
                logger.exception(
                    "Не удалось убрать кнопки заявки %s",
                    message.id,
                )
                return False

        embed = current.embeds[0]
        description = embed.description or ""

        if "Рассмотрел -" in description:
            return False

        embed.description = (
            description
            + f"\n\nРассмотрел - {interaction.user.mention}"
        )

        try:
            await current.edit(
                embed=embed,
                view=None,
            )

        except discord.HTTPException:
            logger.exception(
                "Не удалось отметить заявку %s как рассмотренную",
                message.id,
            )
            return False

        try:
            await current.add_reaction(mark)
        except discord.HTTPException:
            logger.warning(
                "Не удалось добавить реакцию к заявке %s.",
                message.id,
            )

        return True


# ============================================================
# КОМАНДЫ
# ============================================================

@bot.tree.context_menu(
    name="Личное дело",
    guild=discord.Object(id=GUILD_ID),
)
async def personal_case(
    interaction: discord.Interaction,
    member: discord.Member,
):
    await personnel.personal_case_impl(interaction, member)


@bot.tree.command(
    name="панель",
    description="Отправить панель получения роли",
    guild=discord.Object(id=GUILD_ID),
)
@app_commands.checks.has_permissions(administrator=True)
@app_commands.checks.cooldown(1, 5.0)
async def send_panel(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)

    message = await post_panel(
        interaction.channel,
        "roles",
        PANEL_EMBED,
        PanelView(),
    )

    if message is None:
        await interaction.followup.send(
            "Не удалось отправить или обновить панель. Проверь права бота и логи.",
            ephemeral=True,
        )
        return

    await interaction.followup.send(
        "Панель успешно отправлена или обновлена.",
        ephemeral=True,
    )


@send_panel.error
async def send_panel_error(
    interaction: discord.Interaction,
    error: app_commands.AppCommandError,
):
    if isinstance(error, app_commands.CommandOnCooldown):
        message = (
            "Не так быстро! Попробуй снова через "
            f"{error.retry_after:.1f} сек."
        )

    elif isinstance(error, app_commands.MissingPermissions):
        message = "У тебя нет прав администратора для этой команды."

    else:
        original = getattr(error, "original", error)
        logger.error(
            "Ошибка команды /панель",
            exc_info=(
                type(original),
                original,
                original.__traceback__,
            ),
        )
        message = "Произошла ошибка при выполнении команды."

    if interaction.response.is_done():
        await interaction.followup.send(message, ephemeral=True)
    else:
        await interaction.response.send_message(message, ephemeral=True)


@bot.tree.error
async def on_app_command_error(
    interaction: discord.Interaction,
    error: app_commands.AppCommandError,
):
    original = getattr(error, "original", error)

    if isinstance(original, discord.NotFound):
        if getattr(original, "code", None) == 10062:
            return

    logger.error(
        "Ошибка application command",
        exc_info=(
            type(original),
            original,
            original.__traceback__,
        ),
    )

    try:
        if interaction.response.is_done():
            await interaction.followup.send(
                "Произошла ошибка при выполнении команды.",
                ephemeral=True,
            )
        else:
            await interaction.response.send_message(
                "Произошла ошибка при выполнении команды.",
                ephemeral=True,
            )

    except discord.HTTPException:
        pass


# ============================================================
# ПАНЕЛИ ПРИ ЗАПУСКЕ
# ============================================================

PANEL_DEFS = [
    (
        "roles",
        ("получение роли", "получение", "роли"),
        PANEL_EMBED,
        PanelView,
    ),
    (
        "supply",
        ("поставок",),
        SUPPLY_PANEL_EMBED,
        SupplyPanelView,
    ),
    (
        "vacation",
        ("оос отпуск", "отпуск"),
        VACATION_PANEL_EMBED,
        VacationPanelView,
    ),
    (
        "dismissal",
        ("рапорта увольнение", "увольнение"),
        DISMISSAL_PANEL_EMBED,
        DismissalPanelView,
    ),
    (
        "warehouse",
        ("запрос склада", "запрос склад"),
        WAREHOUSE_PANEL_EMBED,
        WarehousePanelView,
    ),
]


# ============================================================
# АВТОМАТИЧЕСКОЕ СНЯТИЕ ЧС
# ============================================================

@tasks.loop(minutes=5)
async def check_blacklist_expiration():
    guild = bot.get_guild(GUILD_ID)

    if guild is None:
        return

    blacklist = data.get("blacklist")

    if not isinstance(blacklist, dict):
        logger.error("Раздел blacklist повреждён.")
        return

    now = datetime.now(timezone.utc)

    expired_users = []

    for user_id, entry in list(blacklist.items()):
        try:
            if not isinstance(entry, dict):
                raise TypeError("Некорректная запись.")

            expires_at = datetime.fromisoformat(entry["expires_at"])

            if expires_at.tzinfo is None:
                expires_at = expires_at.replace(tzinfo=timezone.utc)

            if now >= expires_at:
                expired_users.append(user_id)

        except (ValueError, KeyError, TypeError):
            logger.warning(
                "Некорректная запись ЧС для пользователя %s",
                user_id,
            )

    for user_id in expired_users:
        try:
            numeric_id = int(user_id)

        except (ValueError, TypeError):
            blacklist.pop(user_id, None)
            save_data(data)
            continue

        member = guild.get_member(numeric_id)

        if member is None:
            try:
                member = await guild.fetch_member(numeric_id)

            except discord.NotFound:
                blacklist.pop(user_id, None)
                save_data(data)
                continue

            except discord.HTTPException:
                logger.exception(
                    "Не удалось получить участника %s.",
                    user_id,
                )
                continue

        try:
            name = get_saved_name(numeric_id)

            if not name:
                name = clean_name(member)

            new_nick = f"Уволен | {name}"[:32]

            await member.edit(
                nick=new_nick,
                reason="Истёк срок ЧС — 14 дней",
            )

            blacklist.pop(user_id, None)
            save_data(data)

            logger.info("Срок ЧС истёк: %s", user_id)

        except discord.HTTPException:
            logger.exception(
                "Не удалось снять ЧС с %s.",
                user_id,
            )


@check_blacklist_expiration.before_loop
async def before_blacklist_check():
    await bot.wait_until_ready()


# ============================================================
# ON_READY
# ============================================================

@bot.event
async def on_ready():
    logger.info("Бот запущен: %s", bot.user)

    guild = bot.get_guild(GUILD_ID)

    if guild is None:
        logger.error("Сервер с ID %s не найден.", GUILD_ID)
        return

    for key, keywords, embed, view_class in PANEL_DEFS:
        channel = find_channel(guild, *keywords)

        if channel is None:
            logger.warning(
                "Не найден канал панели '%s'.",
                key,
            )
            continue

        panels = data.get("panels", {})
        panel_channels = data.get("panel_channels", {})

        old_id = panels.get(key) if isinstance(panels, dict) else None
        old_channel_id = (
            panel_channels.get(key)
            if isinstance(panel_channels, dict)
            else None
        )

        if old_id and str(old_channel_id) == str(channel.id):
            try:
                old_message = await channel.fetch_message(int(old_id))

                await old_message.edit(
                    embed=embed,
                    view=view_class(),
                )
                continue

            except discord.NotFound:
                logger.warning(
                    "Панель '%s' удалена. Создаём новую.",
                    key,
                )

            except discord.HTTPException:
                logger.exception(
                    "Не удалось проверить панель '%s'.",
                    key,
                )
                continue

        message = await post_panel(
            channel,
            key,
            embed,
            view_class(),
        )

        if message is None:
            logger.error(
                "Не удалось восстановить панель '%s'.",
                key,
            )

    if not check_blacklist_expiration.is_running():
        check_blacklist_expiration.start()

    logger.info("on_ready полностью завершён.")


# ============================================================
# ПОДКЛЮЧЕНИЕ COGS
# ============================================================

applications.configure_applications(
    data=data,
    save_data=save_data,
    approve_view=ApproveView,
    post_panel=post_panel,
    panel_embed=PANEL_EMBED,
    panel_view=PanelView,
    is_blacklisted=is_blacklisted,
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
    is_blacklisted=is_blacklisted,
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
    staff_check=has_staff,
    parse_footer=parse_footer,
    mark_decided=mark_decided,
    msk=MSK,
    data=data,
    save_data=save_data,
    is_blacklisted=is_blacklisted,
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
    data=data,
    save_data=save_data,
    is_blacklisted=is_blacklisted,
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
    data=data,
    save_data=save_data,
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
    data=data,
    save_data=save_data,
)


# ============================================================
# ЗАПУСК
# ============================================================

bot.run(TOKEN)