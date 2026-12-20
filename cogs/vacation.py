
import asyncio
import logging
from datetime import datetime

import discord
from discord import ui

from cogs.base import BaseView, BaseModal


logger = logging.getLogger("rmrp_bot")

_get_saved_name = None
_clean_name = None
_get_static = None
_post_panel = None
_vacation_panel_embed = None
_staff_check = None
_parse_footer = None
_batch_edit = None
_mark_decided = None
_msk = None

_decision_locks = {}
_decided_messages = set()


def configure_vacation(
    get_saved_name,
    clean_name,
    get_static,
    post_panel,
    vacation_panel_embed,
    staff_check,
    parse_footer,
    batch_edit,
    mark_decided,
    msk,
):
    global _get_saved_name, _clean_name, _get_static
    global _post_panel, _vacation_panel_embed
    global _staff_check, _parse_footer, _batch_edit
    global _mark_decided, _msk

    _get_saved_name = get_saved_name
    _clean_name = clean_name
    _get_static = get_static
    _post_panel = post_panel
    _vacation_panel_embed = vacation_panel_embed
    _staff_check = staff_check
    _parse_footer = parse_footer
    _batch_edit = batch_edit
    _mark_decided = mark_decided
    _msk = msk


def _get_decision_lock(message_id):
    lock = _decision_locks.get(message_id)

    if lock is None:
        lock = asyncio.Lock()
        _decision_locks[message_id] = lock

    return lock


def _clean(value):
    return str(value or "").strip()


def _is_decided(message):
    if message.id in _decided_messages:
        return True

    if not message.embeds:
        return False

    description = message.embeds[0].description or ""

    if "Рассмотрел -" in description:
        return True

    # После обработки кнопки удаляются общей функцией mark_decided.
    if not message.components:
        return True

    return False


async def _safe_post_panel(channel):
    try:
        await _post_panel(
            channel,
            "vacation",
            _vacation_panel_embed,
            VacationPanelView(),
        )
    except Exception:
        logger.exception(
            "Не удалось опубликовать панель отпусков в канале %s",
            getattr(channel, "id", "unknown"),
        )


class VacationModal(BaseModal):
    def __init__(self):
        super().__init__(title="Запрос отпуска")

        self.add_item(
            ui.TextInput(
                label="На какое время отпуск",
                max_length=64,
                placeholder="с 01.01.2026 до 01.02.2026",
                required=True,
            )
        )

        self.add_item(
            ui.TextInput(
                label="Причина",
                style=discord.TextStyle.paragraph,
                max_length=200,
                required=True,
            )
        )

    async def on_submit(self, interaction):
        if interaction.guild is None or interaction.channel is None:
            await interaction.response.send_message(
                "Запрос отпуска можно отправить только на сервере.",
                ephemeral=True,
            )
            return

        period = _clean(self.children[0].value)
        reason = _clean(self.children[1].value)

        if len(period) < 3:
            await interaction.response.send_message(
                "Укажи период отпуска.",
                ephemeral=True,
            )
            return

        if len(reason) < 3:
            await interaction.response.send_message(
                "Укажи причину отпуска.",
                ephemeral=True,
            )
            return

        user = interaction.user

        try:
            saved_name = _get_saved_name(user.id)
            name = saved_name or _clean_name(user)
            static = _get_static(user.id) or "Не указан"
        except Exception:
            logger.exception(
                "Не удалось получить кадровые данные участника %s",
                user.id,
            )
            await interaction.response.send_message(
                "Не удалось получить твои кадровые данные. "
                "Обратись в отдел кадров.",
                ephemeral=True,
            )
            return

        emb = discord.Embed(
            title="🏖 Запрос отпуска",
            description=f"Запрос отпуска от {user.mention}",
            color=discord.Color.gold(),
            timestamp=datetime.now(_msk),
        )

        emb.set_author(
            name=user.display_name,
            icon_url=user.display_avatar.url,
        )

        emb.add_field(
            name="Имя Фамилия",
            value=str(name)[:1024],
            inline=False,
        )

        emb.add_field(
            name="Статик",
            value=str(static)[:1024],
            inline=False,
        )

        emb.add_field(
            name="Отпуск",
            value=period[:1024],
            inline=False,
        )

        emb.add_field(
            name="Причина",
            value=reason[:1024],
            inline=False,
        )

        emb.set_footer(
            text=f"ID заявителя: {user.id} • Тип: ОТПУСК"
        )

        await interaction.response.defer(ephemeral=True)

        try:
            await interaction.channel.send(
                content=user.mention,
                embed=emb,
                view=VacationDecideView(),
            )
        except discord.Forbidden:
            await interaction.followup.send(
                "Бот не может отправить запрос. "
                "Проверь права на отправку сообщений и встраивание ссылок.",
                ephemeral=True,
            )
            return
        except discord.HTTPException:
            logger.exception(
                "Ошибка публикации запроса отпуска от участника %s",
                user.id,
            )
            await interaction.followup.send(
                "Не удалось отправить запрос. Попробуй позже.",
                ephemeral=True,
            )
            return

        await interaction.followup.send(
            "Запрос на отпуск отправлен на рассмотрение!",
            ephemeral=True,
        )

        asyncio.create_task(
            _safe_post_panel(interaction.channel)
        )


class VacationPanelView(BaseView):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label="Запросить отпуск",
        style=discord.ButtonStyle.primary,
        emoji="🏖",
        custom_id="vac_request_btn",
    )
    async def request(self, interaction, _):
        await interaction.response.send_modal(VacationModal())


class VacationDecideView(BaseView):
    def __init__(self):
        super().__init__(timeout=None)

    async def _common(self, interaction):
        if interaction.guild is None or interaction.message is None:
            await interaction.response.send_message(
                "Не удалось определить сервер или сообщение.",
                ephemeral=True,
            )
            return None

        try:
            allowed = await _staff_check(interaction)
        except Exception:
            logger.exception(
                "Ошибка проверки прав при рассмотрении отпуска"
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
                "Не удалось разобрать запрос отпуска %s",
                interaction.message.id,
            )
            applicant_id = None
            request_type = None

        if applicant_id is None or request_type != "ОТПУСК":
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

    async def _finish_decision(
        self,
        interaction,
        emoji,
        success_text,
    ):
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

            if emoji == "✅":
                try:
                    member = (
                        interaction.guild.get_member(applicant_id)
                        or await interaction.guild.fetch_member(applicant_id)
                    )
                except discord.NotFound:
                    await interaction.followup.send(
                        "Заявитель больше не состоит на сервере. "
                        "Запрос не был одобрен.",
                        ephemeral=True,
                    )
                    return
                except discord.Forbidden:
                    await interaction.followup.send(
                        "Бот не может получить данные заявителя.",
                        ephemeral=True,
                    )
                    return
                except discord.HTTPException:
                    logger.exception(
                        "Не удалось получить заявителя %s",
                        applicant_id,
                    )
                    await interaction.followup.send(
                        "Не удалось получить участника сервера. "
                        "Попробуй позже.",
                        ephemeral=True,
                    )
                    return

                name = (
                    _get_saved_name(applicant_id)
                    or _clean_name(member)
                )
                nickname = f"Отпуск | {name}"[:32]

                try:
                    success = await _batch_edit(
                        member,
                        nick=nickname,
                        reason=f"Одобрение отпуска: {interaction.user}",
                    )
                except (discord.Forbidden, discord.HTTPException):
                    logger.exception(
                        "Не удалось установить ник при одобрении отпуска %s",
                        applicant_id,
                    )
                    success = False
                except Exception:
                    logger.exception(
                        "Неожиданная ошибка при изменении ника %s",
                        applicant_id,
                    )
                    success = False

                if not success:
                    await interaction.followup.send(
                        "Не удалось изменить ник участника. "
                        "Проверь иерархию ролей и права бота. "
                        "Запрос оставлен без решения.",
                        ephemeral=True,
                    )
                    return

                # Изменение ника уже произошло. Блокируем повторное
                # выполнение даже в случае ошибки обновления сообщения.
                _decided_messages.add(message_id)

            try:
                result = await _mark_decided(
                    interaction,
                    emoji,
                )
            except (discord.Forbidden, discord.HTTPException):
                logger.exception(
                    "Не удалось обновить сообщение запроса отпуска %s",
                    message_id,
                )
                await interaction.followup.send(
                    "Не удалось обновить сообщение с решением. "
                    "Повторное действие заблокировано в текущем сеансе. "
                    "Проверь сообщение и права бота.",
                    ephemeral=True,
                )
                return
            except Exception:
                logger.exception(
                    "Неожиданная ошибка завершения запроса отпуска %s",
                    message_id,
                )
                await interaction.followup.send(
                    "Произошла ошибка при завершении запроса. "
                    "Повторное действие заблокировано в текущем сеансе.",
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
                success_text,
                ephemeral=True,
            )

    @discord.ui.button(
        label="Одобрить",
        style=discord.ButtonStyle.success,
        emoji="✅",
        custom_id="vac_approve",
    )
    async def approve(self, interaction, _):
        await self._finish_decision(
            interaction,
            "✅",
            "Отпуск одобрен.",
        )

    @discord.ui.button(
        label="Отказать",
        style=discord.ButtonStyle.danger,
        emoji="❌",
        custom_id="vac_deny",
    )
    async def deny(self, interaction, _):
        await self._finish_decision(
            interaction,
            "❌",
            "Запрос на отпуск отклонён.",
        )
