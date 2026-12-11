from __future__ import annotations

import io
import asyncio
import logging
from typing import List, Optional, Sequence

import discord
from discord.errors import Forbidden, HTTPException, InteractionResponded, NotFound

logger = logging.getLogger("discord_digest_bot")
PREVIEW_WEBHOOK_NAME = "digest-preview-relay"

# Previews that still need in-memory state, by message id: a group being delivered,
# or a multi-page group whose pages are deleted together. Everything else is handled
# from the button's custom_id alone, and this is empty again after a restart.
_live_views: dict = {}


def live_preview_view(message_id):
    return _live_views.get(message_id)


def log_preview_link(message, *, platform: str, url: str) -> None:
    """One consistent activity line for every supported social preview."""
    author = getattr(message.author, "nick", None) or _author_display_name(message.author)
    channel = getattr(message.channel, "name", None) or "私人訊息"
    # Display names are user-controlled; keep the activity record on one line.
    author, channel = (str(value).replace("\r", " ").replace("\n", " ") for value in (author, channel))
    logger.info("%s 在 %s 貼了 %s url %s", author, channel, platform, url)


def _author_display_name(author: discord.abc.User) -> str:
    """Pick the most user-friendly display name available for webhook relays."""
    return (
        getattr(author, "display_name", None)
        or getattr(author, "global_name", None)
        or getattr(author, "name", None)
        or "Unknown User"
    )


def _clone_files(files: Sequence[discord.File]) -> List[discord.File]:
    """Clone file buffers so webhook fallback can resend the same attachments safely."""
    clones: List[discord.File] = []
    for file in files:
        file.fp.seek(0)
        data = file.fp.read()
        file.fp.seek(0)
        clones.append(
            discord.File(
                io.BytesIO(data),
                filename=file.filename,
                spoiler=file.spoiler,
                description=file.description,
            )
        )
    return clones


async def _send_via_webhook(
    message: discord.Message,
    *,
    content: Optional[str],
    embed: Optional[discord.Embed],
    files: List[discord.File],
    view: Optional[discord.ui.View | discord.ui.LayoutView],
) -> Optional[discord.Message]:
    """Try to send the preview via webhook so it appears as the original author."""
    channel = message.channel
    guild = message.guild
    if guild is None:
        return None

    webhook_channel: Optional[discord.TextChannel] = None
    thread = None
    if isinstance(channel, discord.Thread):
        webhook_channel = channel.parent
        thread = channel
    elif isinstance(channel, discord.TextChannel):
        webhook_channel = channel

    if webhook_channel is None:
        return None

    me = guild.me
    if me is not None and not webhook_channel.permissions_for(me).manage_webhooks:
        return None

    try:
        hooks = await webhook_channel.webhooks()
    except (Forbidden, HTTPException):
        return None

    interactive_v2 = view is not None and view.has_components_v2() and view.is_dispatchable()
    if interactive_v2:
        # discord.py exposes the creator as user, but not the API's
        # application_id. A webhook created by this bot belongs to its app
        # and can deliver interactive V2 components using the client's state.
        bot_id = getattr(me, "id", None)
        webhook = next((
            hook for hook in hooks
            if hook.name == PREVIEW_WEBHOOK_NAME
            and hook.type is discord.WebhookType.incoming
            and hook.user is not None
            and hook.user.id == bot_id
        ), None)
    else:
        webhook = discord.utils.get(hooks, name=PREVIEW_WEBHOOK_NAME)
    if webhook is None:
        try:
            webhook = await webhook_channel.create_webhook(name=PREVIEW_WEBHOOK_NAME, reason="Relay social preview")
        except (Forbidden, HTTPException):
            return None

    send_kwargs = {
        "content": content,
        "embed": embed,
        "files": files if files else None,
        "view": view,
        "wait": True,
        "username": _author_display_name(message.author),
        "avatar_url": message.author.display_avatar.url if message.author.display_avatar else None,
        "allowed_mentions": discord.AllowedMentions.none(),
    }
    send_kwargs = {k: v for k, v in send_kwargs.items() if v is not None}
    if thread is not None:
        send_kwargs["thread"] = thread

    sent = await webhook.send(**send_kwargs)
    return sent


async def send_preview_as_author(
    message: discord.Message,
    *,
    content: Optional[str] = None,
    embed: Optional[discord.Embed] = None,
    files: Optional[Sequence[discord.File]] = None,
    view: Optional[discord.ui.View | discord.ui.LayoutView] = None,
) -> discord.Message:
    """Relay previews as the Discord author, falling back to the bot if unavailable."""
    channel = message.channel
    source_files = list(files or [])

    if view is not None and view.has_components_v2():
        if content is not None or embed is not None:
            raise ValueError("Components V2 previews must put all text in the view")

    fallback_files = source_files
    if source_files:
        try:
            fallback_files = _clone_files(source_files)
        except Exception:
            fallback_files = source_files

    try:
        webhook_sent = await _send_via_webhook(
            message,
            content=content,
            embed=embed,
            files=source_files,
            view=view,
        )
        if webhook_sent is not None:
            return webhook_sent
    except Exception as exc:
        logger.warning("Webhook 代發預覽失敗，改用 bot 發送：%s", exc)

    send_kwargs = {
        "content": content,
        "embed": embed,
        "files": fallback_files if fallback_files else None,
        "view": view,
        "allowed_mentions": discord.AllowedMentions.none(),
    }
    send_kwargs = {k: v for k, v in send_kwargs.items() if v is not None}
    return await channel.send(**send_kwargs)


async def _rollback_preview_messages(message, sent_messages, *, on_deleted):
    """Preserve per-page failure handling and synchronize confirmed deletions."""
    deleted_ids = []
    for sent in sent_messages:
        try:
            await sent.delete()
            deleted_ids.append(sent.id)
        except (NotFound, HTTPException):
            logger.warning("無法清理未完整送出的社群 V2 預覽", exc_info=True)
    if on_deleted is not None and deleted_ids and getattr(message, "guild", None) is not None:
        try:
            await on_deleted(message.guild.id, message.channel.id, deleted_ids)
        except Exception as exc:
            logger.warning("Preview rollback index cleanup failed: error_type=%s", type(exc).__name__)


async def send_preview_group(message: discord.Message, views: Sequence, *, on_delivered=None, on_deleted=None) -> list:
    """Send every V2 page, link their delete buttons, and roll back partial groups."""
    sent_messages = []
    complete = asyncio.Event()
    # Only the member who shared the link may delete its preview pages.
    owner_id = getattr(getattr(message, "author", None), "id", None)
    for view in views:
        view.delivery_complete = complete
        view.on_deleted = on_deleted
        view.owner_id = owner_id
    try:
        for view in views:
            kwargs = {"view": view}
            if view.files:
                kwargs["files"] = list(view.files)
            sent = await send_preview_as_author(message, **kwargs)
            view.message = sent
            _live_views[sent.id] = view
            sent_messages.append(sent)
            for sent_view in views:
                if sent_view.message is not None:
                    sent_view.related_message_ids = [
                        item.id for item in sent_messages if item.id != sent_view.message.id
                    ]
        if on_delivered is not None:
            await on_delivered(sent_messages)
    except (Exception, asyncio.CancelledError):
        for view in views:
            view.stop()
        for sent in sent_messages:
            _live_views.pop(sent.id, None)
        rollback = asyncio.create_task(_rollback_preview_messages(message, sent_messages, on_deleted=on_deleted))
        cancelled_during_cleanup = False
        while True:
            try:
                await asyncio.shield(rollback)
                break
            except asyncio.CancelledError:
                if rollback.cancelled():
                    raise
                # Keep awaiting the same cleanup task; do not repeat deletions.
                cancelled_during_cleanup = True
        if cancelled_during_cleanup:
            raise asyncio.CancelledError from None
        raise
    else:
        return sent_messages
    finally:
        complete.set()
        if len(sent_messages) == 1:
            # A single page needs nothing beyond its custom_id once delivery is settled.
            _live_views.pop(sent_messages[0].id, None)
        for view in views:
            for file in view.files:
                file.close()
            # A multi-page or timed view may live until restart; retain only
            # CDN/attachment references after sending, not the image buffers.
            view.files.clear()


async def delete_preview_messages(
    interaction: discord.Interaction, related_message_ids: Sequence[int], *, on_deleted=None
) -> None:
    """Delete a social preview and its linked continuation messages."""
    try:
        await interaction.response.send_message("預覽已刪除。", ephemeral=True)
    except InteractionResponded:
        pass

    channel = getattr(interaction.message, "channel", None)
    deleter = getattr(interaction.user, "global_name", None)
    try:
        await interaction.message.delete()
    except (NotFound, HTTPException):
        logger.info("社群預覽刪除失敗：訊息不存在或無法刪除 %s 想刪除 %s 內的預覽", deleter, channel)
        return

    deleted_ids = [interaction.message.id] if getattr(interaction.message, "id", None) is not None else []
    if channel:
        for message_id in list(related_message_ids):
            try:
                related = await channel.fetch_message(message_id)
                await related.delete()
                deleted_ids.append(message_id)
            except (NotFound, HTTPException, AttributeError):
                continue
    for message_id in deleted_ids:
        _live_views.pop(message_id, None)
    guild = getattr(interaction, "guild", None)
    if on_deleted is not None and guild is not None and channel is not None and deleted_ids:
        if not await on_deleted(guild.id, channel.id, deleted_ids):
            await interaction.followup.send(
                "預覽已刪除，但分享紀錄清理失敗；重新貼上仍可能觸發出警。", ephemeral=True)
    logger.info("社群預覽已刪除 %s 刪除了 %s 內的預覽", deleter, channel)


async def cleanup_source_message(message: discord.Message, *, platform: str, url: str) -> None:
    """Delete the original source message, or suppress embeds if delete is not allowed."""
    try:
        await message.delete()
        return
    except (Forbidden, HTTPException, NotFound):
        pass

    try:
        await message.edit(suppress=True)
    except (Forbidden, HTTPException, NotFound):
        logger.warning("無法刪除或收合 %s 原始連結訊息：%s", platform, url)
