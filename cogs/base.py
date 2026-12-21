
import asyncio
import logging
import time

import discord
from discord import ui

from utils.logger import setup_logger


BUTTON_COOLDOWN = 3
_COOLDOWN_CLEANUP_INTERVAL = 300

button_cooldowns = {}
_last_cleanup = 0.0

_cooldown_lock = asyncio.Lock()

logger = setup_logger()


def _cleanup_cooldowns(now: float):
    global _last_cleanup

    if now - _last_cleanup < _COOLDOWN_CLEANUP_INTERVAL:
        return

    expired = [
        key
        for key, timestamp in list(button_cooldowns.items())
        if now - timestamp > BUTTON_COOLDOWN * 2
    ]

    for key in expired:
        button_cooldowns.pop(key, None)

    _last_cleanup = now


async def _send_error(interaction: discord.Interaction):
    message = "Произошла ошибка, попробуй ещё раз."

    try:
        if interaction.response.is_done():
            await interaction.followup.send(
                message,
                ephemeral=True,
            )
        else:
            await interaction.response.send_message(
                message,
                ephemeral=True,
            )

    except (
        discord.NotFound,
        discord.HTTPException,
        discord.Forbidden,
    ):
        pass


class BaseView(ui.View):
    """Базовая защита кнопок от ошибок и частых нажатий."""

    async def interaction_check(
        self,
        interaction: discord.Interaction,
    ) -> bool:
        user_id = interaction.user.id

        item = (
            interaction.data.get("custom_id", "unknown")
            if interaction.data
            else "unknown"
        )

        key = (user_id, item)
        now = time.monotonic()

        async with _cooldown_lock:
            _cleanup_cooldowns(now)

            last_click = button_cooldowns.get(key, 0.0)
            remaining = BUTTON_COOLDOWN - (now - last_click)

            if remaining > 0:
                try:
                    await interaction.response.send_message(
                        f"Не так быстро! Подожди {remaining:.1f} сек.",
                        ephemeral=True,
                    )
                except discord.HTTPException:
                    pass

                return False

            button_cooldowns[key] = now

        return True

    async def on_error(
        self,
        interaction: discord.Interaction,
        error: Exception,
        item: ui.Item,
    ):
        logger.error(
            "Ошибка в View %s, пользователь %s, элемент %s",
            type(self).__name__,
            interaction.user.id,
            getattr(item, "custom_id", "unknown"),
            exc_info=(
                type(error),
                error,
                error.__traceback__,
            ),
        )

        if (
            isinstance(error, discord.NotFound)
            and getattr(error, "code", None) == 10062
        ):
            return

        await _send_error(interaction)


class BaseModal(ui.Modal):
    async def on_error(
        self,
        interaction: discord.Interaction,
        error: Exception,
    ):
        logger.error(
            "Ошибка в Modal %s, пользователь %s",
            type(self).__name__,
            interaction.user.id,
            exc_info=(
                type(error),
                error,
                error.__traceback__,
            ),
        )

        if (
            isinstance(error, discord.NotFound)
            and getattr(error, "code", None) == 10062
        ):
            return

        await _send_error(interaction)
