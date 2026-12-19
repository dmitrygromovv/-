
import time
import discord
from discord import ui


BUTTON_COOLDOWN = 3
button_cooldowns = {}


class BaseView(ui.View):
    """Базовая защита кнопок от ошибок и частых нажатий."""

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        user_id = interaction.user.id

        item = interaction.data.get("custom_id", "unknown") if interaction.data else "unknown"
        key = (user_id, item)

        now = time.monotonic()
        last_click = button_cooldowns.get(key, 0)

        remaining = BUTTON_COOLDOWN - (now - last_click)

        if remaining > 0:
            await interaction.response.send_message(
                f"Не так быстро! Подожди {remaining:.1f} сек.",
                ephemeral=True
            )
            return False

        button_cooldowns[key] = now
        return True

    async def on_error(self, interaction, error, item):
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

        from utils.logger import setup_logger
        setup_logger().exception("Ошибка в view")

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

        from utils.logger import setup_logger
        setup_logger().exception("Ошибка в modal")