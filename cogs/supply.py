
import asyncio
import logging
from datetime import datetime

import discord
from discord import ui

from cogs.base import BaseView


logger = logging.getLogger("rmrp_bot")

_get_org = None
_post_panel = None
_supply_panel_embed = None
_staff_check = None
_parse_footer = None
_mark_decided = None
_msk = None

_decision_locks = {}
_decided_messages = set()

SUPPLY_TYPES = (
    "ОБ-7",
    "РЛС",
    "ВС",
)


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


def _get_decision_lock(message_id):
    lock = _decision_locks.get(message_id)

    if lock is None:
        lock = asyncio.Lock()
        _decision_locks[message_id] = lock

    return lock


def _is_decided(message):
    if message.id in _decided_messages:
        return True

    if not message.embeds:
        return False

    embed = message.embeds[0]
    description = embed.description or ""

    # Основной признак — отметка о рассмотрении в сообщении.
    if "Рассмотрел -" in description:
        return True

    # Если компоненты уже удалены, повторное решение невозможно.
    if not message.components:
        return True

    return False


async def _safe_post_panel(channel):
    try:
        await _post_panel(
            channel,
            "supply",
            _supply_panel_embed,
            SupplyPanelView(),
        )
    except Exception:
        logger.exception(
            "Не удалось опубликовать панель поставок в канале %s",
            getattr(channel, "id", "unknown"),
        )


def _quick_select(options, callback):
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

    class SelectView(BaseView):
        def __init__(self):
            super().__init__(timeout=120)
            self.add_item(Select())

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
            discord.SelectOption(
                label=supply_type,
                value=supply_type,
            )
            for supply_type in SUPPLY_TYPES
        ]

        async def on_pick(sel_interaction):
            if (
                sel_interaction.guild is None
                or sel_interaction.channel is None
            ):
                await sel_interaction.response.send_message(
                    "Запрос можно отправить только на сервере.",
                    ephemeral=True,
                )
                return

            values = sel_interaction.data.get("values", [])

            if (
                len(values) != 1
                or values[0] not in SUPPLY_TYPES
            ):
                await sel_interaction.response.send_message(
                    "Выбран недопустимый тип поставки.",
                    ephemeral=True,
                )
                return

            user = sel_interaction.user
            supply_type = values[0]

            try:
                organization = _get_org(user.id)
            except Exception:
                logger.exception(
                    "Ошибка получения организации участника %s",
                    user.id,
                )
                organization = None

            if (
                not organization
                or not str(organization).strip()
                or str(organization).strip() == "—"
            ):
                await sel_interaction.response.send_message(
                    "Не удалось определить твою организацию. "
                    "Обратись в отдел кадров для проверки данных.",
                    ephemeral=True,
                )
                return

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
                value=str(organization)[:1024],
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

            await sel_interaction.response.defer(ephemeral=True)

            try:
                await sel_interaction.channel.send(
                    embed=emb,
                    view=SupplyDecideView(),
                )
            except discord.Forbidden:
                await sel_interaction.followup.send(
                    "Бот не может опубликовать запрос. "
                    "Проверь права на отправку сообщений и "
                    "встраивание ссылок.",
                    ephemeral=True,
                )
                return
            except discord.HTTPException:
                logger.exception(
                    "Не удалось отправить запрос поставки от %s",
                    user.id,
                )
                await sel_interaction.followup.send(
                    "Не удалось отправить запрос. Попробуй позже.",
                    ephemeral=True,
                )
                return

            await sel_interaction.followup.send(
                "Запрос на поставку отправлен!",
                ephemeral=True,
            )

            asyncio.create_task(
                _safe_post_panel(sel_interaction.channel)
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
        if (
            interaction.guild is None
            or interaction.message is None
        ):
            await interaction.response.send_message(
                "Не удалось определить сервер или запрос.",
                ephemeral=True,
            )
            return None

        try:
            allowed = await _staff_check(interaction)
        except Exception:
            logger.exception(
                "Ошибка проверки прав при обработке поставки"
            )
            if not interaction.response.is_done():
                await interaction.response.send_message(
                    "Не удалось проверить права. Попробуй позже.",
                    ephemeral=True,
                )
            return None

        if not allowed:
            return None

        try:
            applicant_id, request_type, _ = _parse_footer(
                interaction.message
            )
        except Exception:
            logger.exception(
                "Не удалось разобрать запрос поставки %s",
                interaction.message.id,
            )
            applicant_id = None
            request_type = None

        if applicant_id is None or request_type != "ПОСТАВКА":
            await interaction.response.send_message(
                "Не удалось определить заявителя или тип запроса.",
                ephemeral=True,
            )
            return None

        if applicant_id == interaction.user.id:
            await interaction.response.send_message(
                "Нельзя одобрять или отклонять собственный запрос.",
                ephemeral=True,
            )
            return None

        return applicant_id

    async def _decide(self, interaction, emoji, result_text):
        applicant_id = await self._common(interaction)

        if applicant_id is None:
            return

        message = interaction.message
        message_id = message.id

        async with _get_decision_lock(message_id):
            if _is_decided(message):
                await interaction.response.send_message(
                    "Этот запрос уже был обработан.",
                    ephemeral=True,
                )
                return

            await interaction.response.defer(ephemeral=True)

            try:
                result = await _mark_decided(
                    interaction,
                    emoji,
                )
            except (discord.Forbidden, discord.HTTPException):
                logger.exception(
                    "Не удалось отметить запрос поставки %s",
                    message_id,
                )
                await interaction.followup.send(
                    "Не удалось отметить запрос как обработанный. "
                    "Проверь права бота.",
                    ephemeral=True,
                )
                return
            except Exception:
                logger.exception(
                    "Неожиданная ошибка при обработке поставки %s",
                    message_id,
                )
                await interaction.followup.send(
                    "Произошла ошибка при обработке запроса.",
                    ephemeral=True,
                )
                return

            if result is False:
                await interaction.followup.send(
                    "Не удалось завершить обработку запроса. "
                    "Проверь сообщение и права бота.",
                    ephemeral=True,
                )
                return

            _decided_messages.add(message_id)

            await interaction.followup.send(
                result_text,
                ephemeral=True,
            )

    @discord.ui.button(
        label="Одобрить",
        style=discord.ButtonStyle.success,
        emoji="✅",
        custom_id="sup_approve",
    )
    async def approve(self, interaction, _):
        await self._decide(
            interaction,
            "✅",
            "Запрос на поставку одобрен.",
        )

    @discord.ui.button(
        label="Отказать",
        style=discord.ButtonStyle.danger,
        emoji="❌",
        custom_id="sup_deny",
    )
    async def deny(self, interaction, _):
        await self._decide(
            interaction,
            "❌",
            "Запрос на поставку отклонён.",
        )
