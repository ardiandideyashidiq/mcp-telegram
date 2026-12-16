"""MCP Telegram Server."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime

from mcp.server.mcpserver import Context, MCPServer
from mcp.types import ToolAnnotations

from mcp_telegram.telegram import Telegram
from mcp_telegram.types import (
    Dialog,
    DownloadedMedia,
    ExportedChat,
    ForumTopic,
    Message,
    Messages,
    Topics,
)
from mcp_telegram.utils import parse_entity


@dataclass
class AppContext:
    """Application context shared across MCP tool handlers."""

    tg: Telegram


@asynccontextmanager
async def app_lifespan(server: MCPServer) -> AsyncGenerator[AppContext, None]:
    """Lifespan manager for the app.

    This will connect to Telegram on startup and disconnect on shutdown.
    """
    tg = Telegram()
    tg.create_client()
    await tg.client.connect()
    try:
        yield AppContext(tg=tg)
    finally:
        await tg.client.disconnect()  # type: ignore


mcp = MCPServer(
    "mcp-telegram",
    lifespan=app_lifespan,
)


@mcp.tool(
    title="Send Message",
    annotations=ToolAnnotations(
        read_only_hint=False,
        destructive_hint=False,
        idempotent_hint=False,
        open_world_hint=True,
    ),
)
async def send_message(
    entity: str,
    ctx: Context[AppContext],
    message: str = "",
    file_path: list[str] | None = None,
    reply_to: int | None = None,
    topic_id: int | None = None,
) -> str:
    """Send a message to a Telegram user, group, channel, or forum topic.

    It allows sending text messages to any Telegram entity identified by `entity`.

    !IMPORTANT: If you are not sure about the entity, use the `search_dialogs`
    tool and ask the user to select the correct entity from the list.
    For forum supergroups, use `get_topics` to find the `topic_id` and pass it
    to send a message into a specific topic.

    Args:
        entity (`str`): The identifier of where to send the message.
            This can be a Telegram chat ID, a username, a phone number
            (in format '+1234567890'), or a group/channel username. The special
            value "me" can be used to send a message to yourself.

        message (`str`, optional): The text message to be sent.
            The message supports Markdown formatting including **bold**, __italic__,
            `monospace`, and [URL](links). The maximum length for a message is 35,000
            bytes or 4,096 characters.

        file_path (`list[str]`, optional): The list of paths to the files to be sent.

        reply_to (`int`, optional): The message ID to reply to.

        topic_id (`int`, optional): The forum topic ID to send the message to.
            Only applicable to forum-enabled supergroups.

    Returns:
        `str`:
            A success message if sent, or an error message if failed.
    """

    _entity = parse_entity(entity)
    tg = ctx.request_context.lifespan_context.tg

    await tg.send_message(
        _entity,
        message,
        file_path=file_path,
        reply_to=reply_to,
        topic_id=topic_id,
    )

    return f"Message sent to {entity}" + (
        f" (topic {topic_id})" if topic_id is not None else ""
    )


@mcp.tool(
    title="Edit Message",
    annotations=ToolAnnotations(
        read_only_hint=False,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=True,
    ),
)
async def edit_message(
    entity: str, message_id: int, message: str, ctx: Context[AppContext]
) -> str:
    """Edit a message from a specific entity.

    Edits a message from a specific entity.

    !IMPORTANT: If the entity is not found, it will return an error message.
    If you are not sure about the entity, use the `search_dialogs`
    tool and ask the user to select the correct entity from the list.
    If you are not sure about the message ID, use the `get_messages`
    tool to get the message ID.

    Args:
        entity (`str`): The identifier of the entity.
        message_id (`int`): The ID of the message to edit.
        message (`str`): The message to edit the message to.

    Returns:
        `str`:
            A success message if edited, or an error message if failed.
    """

    _entity = parse_entity(entity)
    tg = ctx.request_context.lifespan_context.tg

    await tg.edit_message(_entity, message_id, message)

    return f"Message edited in {entity}"


@mcp.tool(
    title="Delete Message",
    annotations=ToolAnnotations(
        read_only_hint=False,
        destructive_hint=True,
        idempotent_hint=True,
        open_world_hint=True,
    ),
)
async def delete_message(
    entity: str, message_ids: list[int], ctx: Context[AppContext]
) -> str:
    """Delete messages from a specific entity.

    Deletes messages from a specific entity.

    !IMPORTANT: If the entity is not found, it will return an error message.
    If you are not sure about the entity, use the `search_dialogs`
    tool and ask the user to select the correct entity from the list.
    If you are not sure about the message IDs, use the `get_messages`
    tool to get the message IDs.

    Args:
        entity (`str`): The identifier of the entity.
        message_ids (`list[int]`): The IDs of the messages to delete.

    Returns:
        `str`:
            A success message if deleted, or an error message if failed.
    """

    _entity = parse_entity(entity)
    tg = ctx.request_context.lifespan_context.tg

    await tg.delete_message(_entity, message_ids)

    return f"Messages deleted from {entity}"


@mcp.tool(
    title="Search Dialogs",
    annotations=ToolAnnotations(
        read_only_hint=True,
        open_world_hint=True,
    ),
)
async def search_dialogs(
    query: str,
    ctx: Context[AppContext],
    limit: int = 10,
    global_search: bool = False,
) -> list[Dialog]:
    """Search for users, groups, and channels.

    Retrieves users, groups, and channels and filters them based
    on the provided query. The query performs a case-insensitive search.

    !IMPORTANT: If the query doesn't return the correct results, it means that
    the query is not specific enough. Try to be more specific with the query or
    use a different query.

    Args:
        query (`str`): A query string to filter the dialogs.
            The search will return only dialogs where the query string is
            found within the dialog's title or username.

        limit (`int`, optional): The maximum number of dialogs to return.
            Defaults to 10. The limit must be greater than 0.

        global_search (`bool`, optional): Whether to perform a global search.
            Defaults to False.

    Returns:
        `list[Dialog]`: A list of dialogs that match the query if successful,
            or an error message if request failed.
    """

    tg = ctx.request_context.lifespan_context.tg
    return await tg.search_dialogs(query, limit, global_search)


@mcp.tool(
    title="Get Draft",
    annotations=ToolAnnotations(
        read_only_hint=True,
        open_world_hint=True,
    ),
)
async def get_draft(entity: str, ctx: Context[AppContext]) -> str:
    """Get the draft message for a specific entity.

    Finds the draft message for an entity specified by username, chat_id,
    phone number, or 'me'.

    !IMPORTANT: If the entity is not found, it will return an error message.
    If you are not sure about the entity, use the `search_dialogs`
    tool and ask the user to select the correct entity from the list.

    Args:
        entity (`str`):
            The identifier of the entity to get the draft message for.
            This can be a Telegram chat ID, a username, a phone number, or 'me'.

    Returns:
        `str`:
            The draft message (empty string if no draft) for the specific entity
            or an error message if request failed.
    """

    _entity = parse_entity(entity)
    tg = ctx.request_context.lifespan_context.tg

    return await tg.get_draft(_entity)


@mcp.tool(
    title="Set Draft",
    annotations=ToolAnnotations(
        read_only_hint=False,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=True,
    ),
)
async def set_draft(entity: str, message: str, ctx: Context[AppContext]) -> str:
    """Set a draft message for a specific entity.

    Sets a draft message for an entity specified by username, chat_id,
    phone number, or 'me'.

    !IMPORTANT: If the entity is not found, it will return an error message.
    If you are not sure about the entity, use the `search_dialogs`
    tool and ask the user to select the correct entity from the list.

    Args:
        entity (`str`):
            The identifier of the entity to save the draft message for.
            This can be a Telegram chat ID, a username, a phone number, or 'me'.

        message (`str`):
            The message to save as a draft.

    Returns:
        `str`:
            A success message if saved, or an error message if failed.
    """

    _entity = parse_entity(entity)
    tg = ctx.request_context.lifespan_context.tg

    await tg.set_draft(_entity, message)

    return f"Draft saved for {_entity}"


@mcp.tool(
    title="Get Messages",
    annotations=ToolAnnotations(
        read_only_hint=False,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=True,
    ),
)
async def get_messages(
    entity: str,
    ctx: Context[AppContext],
    limit: int = 10,
    start_date: datetime | None = None,
    end_date: datetime | None = None,
    unread: bool = False,
    mark_as_read: bool = False,
    topic_id: int | None = None,
) -> Messages:
    """Get messages from a specific entity or forum topic.

    Retrieves messages from an entity specified by username, chat_id,
    phone number, or 'me'. For forum supergroups, pass `topic_id` to read
    messages from a specific topic.

    !IMPORTANT: If the entity is not found, it will return an error message.
    If you are not sure about the entity, use the `search_dialogs`
    tool and ask the user to select the correct entity from the list.
    For forum supergroups, use `get_topics` to find the `topic_id`.

    Args:
        entity (`str`):
            The identifier of the entity to get messages from.
            This can be a Telegram chat ID, a username, a phone number, or 'me'.

        limit (`int`, optional):
            The maximum number of messages to retrieve.
            Defaults to 10.

        start_date (`datetime`, optional):
            The start date of the messages to retrieve.

        end_date (`datetime`, optional):
            The end date of the messages to retrieve.

        unread (`bool`, optional):
            Whether to get only unread messages.
            Defaults to False.

        mark_as_read (`bool`, optional):
            Whether to mark the messages as read.
            Defaults to False.

        topic_id (`int`, optional):
            The forum topic ID to get messages from.
            Defaults to None.

    Returns:
        `Messages`:
            A list of messages from the entity and the dialog the messages
            belong to if successful, or an error message if request failed.
    """

    _entity = parse_entity(entity)
    tg = ctx.request_context.lifespan_context.tg

    return await tg.get_messages(
        _entity,
        limit=limit,
        start_date=start_date,
        end_date=end_date,
        unread=unread,
        mark_as_read=mark_as_read,
        topic_id=topic_id,
    )


@mcp.tool(
    title="Download Media",
    annotations=ToolAnnotations(
        read_only_hint=False,
        destructive_hint=False,
        open_world_hint=True,
    ),
)
async def media_download(
    entity: str,
    message_id: int,
    ctx: Context[AppContext],
    path: str | None = None,
) -> DownloadedMedia:
    """Download media from a specific message to a unique local file.

    Retrieves media from an entity specified by username, chat_id,
    phone number, or 'me' and saves it to a local directory with a unique name.

    !IMPORTANT: If the entity is not found, it will return an error message.
    If you are not sure about the entity, use the `search_dialogs`
    tool and ask the user to select the correct entity from the list.

    Args:
        entity (`str`):
            The identifier of the entity where the message exists.
            This can be a Telegram chat ID, a username, a phone number, or 'me'.

        message_id (`int`):
            The ID of the message containing the media to download.

        path (`str`, optional):
            The path to save the downloaded media.
            Defaults to a Path corresponding to `XDG_STATE_HOME`.

    Returns:
        `DownloadedMedia`:
            An object containing the absolute path and media details
            of the downloaded file if successful or an error message.
    """
    _entity = parse_entity(entity)
    tg = ctx.request_context.lifespan_context.tg

    return await tg.download_media(_entity, message_id, path)


@mcp.tool(
    title="Get Message from Link",
    annotations=ToolAnnotations(
        read_only_hint=True,
        open_world_hint=True,
    ),
)
async def message_from_link(link: str, ctx: Context[AppContext]) -> Message:
    """Get a message from a link.

    Retrieves a message from a link.

    !IMPORTANT: If the link is not a valid Telegram message link, or the account
    is not authorized to access the message, it will return an error message.

    Args:
        link (`str`): The link to the message.

    Returns:
        `Message`: The message from the link if successful, or an error message.
    """

    tg = ctx.request_context.lifespan_context.tg
    return await tg.message_from_link(link)


@mcp.tool(
    title="Get Forum Topics",
    annotations=ToolAnnotations(
        read_only_hint=True,
        open_world_hint=True,
    ),
)
async def get_topics(
    entity: str,
    ctx: Context[AppContext],
    limit: int = 20,
    query: str | None = None,
) -> Topics:
    """List topics in a Telegram forum-enabled supergroup.

    Retrieves forum topics with their topic IDs, titles, unread counts, and
    metadata. Use the returned topic IDs with `get_messages` or `send_message`
    to read from or write to a specific topic.

    !IMPORTANT: If you are not sure about the entity, use the `search_dialogs`
    tool first. Only forum-enabled supergroups have topics.

    Args:
        entity (`str`):
            The identifier of the forum supergroup. This can be a Telegram chat
            ID, a username, a phone number, or a group username.

        limit (`int`, optional):
            The maximum number of topics to return. Defaults to 20.

        query (`str`, optional):
            Optional text to filter topics by title.

    Returns:
        `Topics`: The list of forum topics and the total topic count.
    """

    _entity = parse_entity(entity)
    tg = ctx.request_context.lifespan_context.tg

    return await tg.get_topics(_entity, limit=limit, query=query)


@mcp.tool(
    title="Get Forum Topic",
    annotations=ToolAnnotations(
        read_only_hint=True,
        open_world_hint=True,
    ),
)
async def get_topic(entity: str, topic_id: int, ctx: Context[AppContext]) -> ForumTopic:
    """Get details of a single topic in a Telegram forum supergroup.

    Args:
        entity (`str`): The identifier of the forum supergroup.
        topic_id (`int`): The ID of the topic, e.g. from `get_topics` or a
            topic link like `https://t.me/group/2242`.

    Returns:
        `ForumTopic`: The requested topic details.
    """

    _entity = parse_entity(entity)
    tg = ctx.request_context.lifespan_context.tg

    return await tg.get_topic(_entity, topic_id)


@mcp.tool(
    title="Get Forum Topic from Link",
    annotations=ToolAnnotations(
        read_only_hint=True,
        open_world_hint=True,
    ),
)
async def get_topic_from_link(link: str, ctx: Context[AppContext]) -> ForumTopic:
    """Get a forum topic from a Telegram topic link.

    Supports links such as `https://t.me/groupusername/2242`, where the
    trailing number is the topic ID.

    Args:
        link (`str`): The Telegram topic link.

    Returns:
        `ForumTopic`: The topic referenced by the link.
    """

    tg = ctx.request_context.lifespan_context.tg
    return await tg.get_topic_from_link(link)


@mcp.tool(
    title="Export Chat to Markdown",
    annotations=ToolAnnotations(
        read_only_hint=False,
        destructive_hint=False,
        idempotent_hint=False,
        open_world_hint=True,
    ),
)
async def export_chat_markdown(
    entity: str,
    ctx: Context[AppContext],
    topic_id: int | None = None,
    limit: int = 1000,
    path: str | None = None,
) -> ExportedChat:
    """Export a chat or forum topic to a Markdown file without media.

    Writes message history (sender, date, text, and reply metadata) to a
    Markdown file. Media attachments are not downloaded; they are marked as
    omitted.

    !IMPORTANT: If you are not sure about the entity, use the `search_dialogs`
    tool first. For forum supergroups, use `get_topics` to find the `topic_id`.

    Args:
        entity (`str`):
            The identifier of the chat, group, channel, or forum to export.
            This can be a Telegram chat ID, username, phone number, or 'me'.

        topic_id (`int`, optional):
            Export only messages from this forum topic. Defaults to None.

        limit (`int`, optional):
            The maximum number of messages to export. Defaults to 1000.

        path (`str`, optional):
            The directory to save the Markdown file. Defaults to the XDG
            state `exports` directory.

    Returns:
        `ExportedChat`: The exported file path, message count, dialog, and
            topic details.
    """

    _entity = parse_entity(entity)
    tg = ctx.request_context.lifespan_context.tg

    return await tg.export_chat_markdown(
        _entity,
        limit=limit,
        topic_id=topic_id,
        path=path,
    )
