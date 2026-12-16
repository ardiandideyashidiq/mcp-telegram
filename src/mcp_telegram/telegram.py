"""Telegram client wrapper."""

import itertools
import json
import logging
import os
import re
import uuid

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from pydantic import SecretStr, ValidationError
from pydantic_settings import BaseSettings
from telethon import TelegramClient, hints, types, utils  # type: ignore
from telethon.tl import custom, functions, patched  # type: ignore
from xdg_base_dirs import xdg_state_home

from mcp_telegram.types import (
    Dialog,
    DownloadedMedia,
    ExportedChat,
    ForumTopic,
    Media,
    Message,
    Messages,
    Topics,
)
from mcp_telegram.utils import get_unique_filename, parse_telegram_url

logger = logging.getLogger(__name__)


class Settings(BaseSettings):
    """Settings for the Telegram client."""

    api_id: str
    api_hash: SecretStr


class Telegram:
    """Wrapper around `telethon.TelegramClient` class."""

    def __init__(self):
        self._state_dir = xdg_state_home() / "mcp-telegram"
        self._state_dir.mkdir(parents=True, exist_ok=True)

        self._session_file = self._state_dir / "session"
        self._credentials_file = self._state_dir / "credentials.json"

        self._downloads_dir = self._state_dir / "downloads"
        self._downloads_dir.mkdir(parents=True, exist_ok=True)

        self._exports_dir = self._state_dir / "exports"
        self._exports_dir.mkdir(parents=True, exist_ok=True)

        self._client: TelegramClient | None = None

    @property
    def client(self) -> TelegramClient:
        if self._client is None:
            raise RuntimeError("Client not created!")
        return self._client

    @property
    def session_file(self) -> Path:
        return self._session_file

    @property
    def credentials_file(self) -> Path:
        return self._credentials_file

    def save_credentials(self, api_id: str, api_hash: str) -> None:
        """Persist Telegram API credentials locally with restricted permissions."""
        data = {"api_id": api_id, "api_hash": api_hash}
        self._credentials_file.write_text(json.dumps(data), encoding="utf-8")
        try:
            os.chmod(self._credentials_file, 0o600)
        except OSError:
            pass

    def load_credentials(self) -> tuple[str, str] | None:
        """Load saved Telegram API credentials if present."""
        if not self._credentials_file.exists():
            return None
        try:
            data: Any = json.loads(self._credentials_file.read_text(encoding="utf-8"))
            api_id = data.get("api_id")
            api_hash = data.get("api_hash")
            if isinstance(api_id, str) and isinstance(api_hash, str):
                return api_id, api_hash
        except (OSError, json.JSONDecodeError, AttributeError):
            logger.warning("Failed to read saved credentials file.")
        return None

    def create_client(
        self, api_id: str | None = None, api_hash: str | None = None
    ) -> TelegramClient:
        """Create a Telegram client.

        If `api_id` and `api_hash` are not provided, the client
        will use the default values from the `Settings` class.

        Args:
            api_id (`int`, optional): The API ID for the Telegram client.
            api_hash (`str`, optional): The API hash for the Telegram client.

        Returns:
            `telethon.TelegramClient`: The created Telegram client.

        Raises:
            `pydantic_core.ValidationError`: If `api_id` and `api_hash`
            are not provided.
        """
        if self._client is not None:
            return self._client

        settings: Settings
        if api_id is None or api_hash is None:
            try:
                settings = Settings()  # type: ignore
            except ValidationError:
                saved = self.load_credentials()
                if saved is None:
                    raise
                settings = Settings(api_id=saved[0], api_hash=SecretStr(saved[1]))
        else:
            settings = Settings(api_id=api_id, api_hash=SecretStr(api_hash))

        self._client = TelegramClient(
            session=self._session_file,
            api_id=int(settings.api_id),
            api_hash=settings.api_hash.get_secret_value(),
        )

        return self._client

    async def send_message(
        self,
        entity: str | int,
        message: str = "",
        file_path: list[str] | None = None,
        reply_to: int | None = None,
        topic_id: int | None = None,
    ) -> None:
        """Send a message to a Telegram user, group, channel, or forum topic.

        Args:
            entity (`str | int`): The recipient of the message.
            message (`str`, optional): The message to send.
            file_path (`list[str]`, optional): The list of paths to the files
                to be sent.
            reply_to (`int`, optional): The message ID to reply to.
            topic_id (`int`, optional): The forum topic ID to send the message
                to. Only applicable to forum-enabled supergroups.

        Raises:
            `FileNotFoundError`: If a file does not exist or is not a file.
        """

        if file_path:
            for path in file_path:
                _path = Path(path)
                if not _path.exists() or not _path.is_file():
                    logger.error(f"File {path} does not exist or is not a file.")
                    raise FileNotFoundError(
                        f"File {path} does not exist or is not a file."
                    )

        if topic_id is not None:
            await self._send_topic_message(
                entity,
                topic_id,
                message,
                file_path=file_path,
                reply_to=reply_to,
            )
            return

        await self.client.send_message(  # type: ignore
            entity,
            message,
            file=file_path,  # type: ignore
            reply_to=reply_to,  # type: ignore
        )

    @staticmethod
    def _topic_reply_header(topic_id: int, reply_to: int | None = None) -> Any:
        """Build an `InputReplyToMessage` pointing to a forum topic."""

        return types.InputReplyToMessage(
            reply_to_msg_id=reply_to if reply_to is not None else topic_id,
            top_msg_id=topic_id,
        )

    async def _send_topic_message(
        self,
        entity: str | int,
        topic_id: int,
        message: str = "",
        file_path: list[str] | None = None,
        reply_to: int | None = None,
    ) -> None:
        """Send a text message or files to a specific forum topic."""

        _entity: Any = await self.client.get_entity(entity)
        peer: Any = await self.client.get_input_entity(_entity)
        reply_header = self._topic_reply_header(topic_id, reply_to)

        if not file_path:
            parsed: Any = await self.client._parse_message_text(message, ())  # type: ignore
            request = functions.messages.SendMessageRequest(
                peer=peer,
                message=parsed[0],
                entities=parsed[1],
                reply_to=reply_header,
            )
            await self.client(request)
            return

        for index, path in enumerate(file_path):
            caption = message if index == 0 else ""
            parsed = await self.client._parse_message_text(caption, ())  # type: ignore
            uploaded: Any = await self.client._file_to_media(path)  # type: ignore
            if not uploaded[1]:
                raise TypeError(f"Cannot use {path!r} as file")
            request = functions.messages.SendMediaRequest(
                peer=peer,
                media=uploaded[1],
                message=parsed[0],
                entities=parsed[1],
                reply_to=reply_header,
            )
            await self.client(request)

    async def edit_message(
        self, entity: str | int, message_id: int, message: str
    ) -> None:
        """Edit a message from a specific entity.

        Args:
            entity (`str | int`): The identifier of the entity.
            message_id (`int`): The ID of the message to edit.
            message (`str`): The message to edit the message to.
        """
        await self.client.edit_message(entity, message_id, message)

    async def delete_message(self, entity: str | int, message_ids: list[int]) -> None:
        """Delete a message from a specific entity.

        Args:
            entity (`str | int`): The identifier of the entity.
            message_ids (`list[int]`): The IDs of the messages to delete.
        """
        await self.client.delete_messages(entity, message_ids)

    async def get_draft(self, entity: str | int) -> str:
        """Get the draft message from a specific entity.

        Args:
            entity (`str | int`): The identifier of the entity.

        Returns:
            `str`: The draft message from the specific entity.
        """
        draft = await self.client.get_drafts(entity)

        assert isinstance(draft, custom.Draft)

        if isinstance(draft.text, str):  # type: ignore
            return draft.text

        return ""

    async def set_draft(self, entity: str | int, message: str) -> None:
        """Set a draft message for a specific entity.

        Args:
            entity (`str | int`): The identifier of the entity.
            message (`str`): The message to save as a draft.
        """

        peer_id = await self.client.get_peer_id(entity)
        draft = await self.client.get_drafts(peer_id)

        assert isinstance(draft, custom.Draft)

        await draft.set_message(message)  # type: ignore

    async def get_messages(
        self,
        entity: str | int,
        limit: int = 20,
        start_date: datetime | None = None,
        end_date: datetime | None = None,
        unread: bool = False,
        mark_as_read: bool = False,
        topic_id: int | None = None,
    ) -> Messages:
        """Get messages from a specific entity or forum topic.

        Args:
            entity (`str | int`):
                The entity to get messages from.
            limit (`int`, optional):
                The maximum number of messages to get. Defaults to 20.
            start_date (`datetime`, optional):
                The start date of the messages to get.
            end_date (`datetime`, optional):
                The end date of the messages to get.
            unread (`bool`, optional):
                Whether to get only unread messages. Defaults to False.
            mark_as_read (`bool`, optional):
                Whether to mark the messages as read. Defaults to False.
            topic_id (`int`, optional):
                The forum topic ID to get messages from. Defaults to None.

        Returns:
            `list[Message]`:
                A list of messages from the specific entity, ordered newest to oldest.
        """

        if end_date is None:
            end_date = datetime.now(UTC)

        # make it very old if start_date is not provided
        if start_date is None:
            start_date = end_date - timedelta(days=10000)

        # make sure the dates are timezone-aware
        if start_date.tzinfo is None:
            start_date = start_date.replace(tzinfo=UTC)
        if end_date.tzinfo is None:
            end_date = end_date.replace(tzinfo=UTC)

        _entity = await self.client.get_entity(entity)
        assert isinstance(_entity, hints.Entity)
        dialog = Dialog.from_entity(_entity)

        if unread:
            if not dialog or dialog.unread_messages_count == 0:
                return Messages(messages=[], dialog=dialog)
            limit = min(limit, dialog.unread_messages_count)

        iter_kwargs: dict[str, Any] = {
            "offset_date": end_date,  # fetching messages older than end_date
        }
        if topic_id is not None:
            iter_kwargs["reply_to"] = topic_id

        results: list[Message] = []
        async for message in self.client.iter_messages(  # type: ignore
            _entity,
            **iter_kwargs,
        ):
            # Skip service messages and empty messages immediately
            if not isinstance(message, patched.Message) or isinstance(
                message, patched.MessageService | patched.MessageEmpty
            ):
                continue

            if message.date is None:
                continue

            if message.date < start_date or len(results) >= limit:
                break

            if mark_as_read:
                try:
                    await message.mark_read()
                except Exception as e:
                    logger.warning(f"Failed to mark message {message.id} as read: {e}")

            results.append(Message.from_message(message))

        return Messages(messages=results, dialog=dialog)

    async def download_media(
        self, entity: str | int, message_id: int, path: str | None = None
    ) -> DownloadedMedia:
        """Download media attached to a specific message to a unique local file.

        Args:
            entity (`str | int`): The chat/user where the message exists.
            message_id (`int`): The ID of the message containing the media.

        Returns:
            `DownloadedMedia`: An object containing the absolute path
                             and media details of the downloaded file.
        """

        # Fetch the specific message
        message = await self.client.get_messages(entity, ids=message_id)  # type: ignore

        if not message or not isinstance(message, patched.Message):
            raise ValueError(
                f"Message {message_id} not found or invalid in entity {entity}."
            )

        media = Media.from_message(message)
        if not media:
            raise ValueError(
                f"Message {message_id} in entity {entity} does not contain \
                    downloadable media."
            )

        filename = get_unique_filename(message)
        if path:
            filepath = Path(path) / filename
        else:
            filepath = self._downloads_dir / filename

        # Attempt to download the media to the specified file path
        try:
            downloaded_path = await message.download_media(file=filepath)  # type: ignore
        except Exception as e:
            logger.error(
                f"Error during media download for message {message_id} "
                f"in entity {entity}: {e}",
                exc_info=True,
            )
            raise e

        if downloaded_path and isinstance(downloaded_path, str):
            absolute_path = str(Path(downloaded_path).resolve())
            logger.info(
                f"Successfully downloaded media for message {message_id} \
                    to {absolute_path}."
            )
            return DownloadedMedia(path=absolute_path, media=media)

        raise ValueError(
            f"Failed to download media for message {message_id}. "
            f"download_media returned: {downloaded_path}"
        )

    async def message_from_link(self, link: str) -> Message:
        """Get a message from a link.

        Args:
            link (`str`): The link to get the message from.

        Returns:
            `Message`: The message from the link.

        Raises:
            `ValueError`: If the link is not a valid Telegram link.
        """

        # Parse the link to get the entity and message ID
        parsed_result = parse_telegram_url(link)

        if parsed_result is None:
            raise ValueError(
                f"Could not parse valid entity/message ID from link: {link}"
            )

        entity, message_id = parsed_result

        # Fetch the specific message using the parsed entity and ID
        message = await self.client.get_messages(entity, ids=message_id)  # type: ignore

        if not message or not isinstance(message, patched.Message):
            raise ValueError(
                f"Could not retrieve message {message_id} from entity {entity} \
                    (parsed from link: {link})"
            )

        return Message.from_message(message)

    async def _can_send_message(self, entity: hints.Entity) -> bool:
        """Check if the logged-in account can send messages to an entity.

        Args:
            entity (`hints.Entity`): The entity to check.

        Returns:
            `bool`: Whether the account can send messages to the entity.
        """

        if isinstance(entity, types.User):
            return True
        else:
            try:
                permissions = await self.client.get_permissions(entity, "me")
                assert isinstance(permissions, custom.ParticipantPermissions)

                if permissions.is_creator or (
                    permissions.is_admin and permissions.post_messages
                ):
                    return True

                if isinstance(entity, types.Channel) and entity.broadcast:
                    return False  # Regular members can't send to broadcast channels

                if permissions.is_banned:
                    assert isinstance(
                        permissions.participant,  # type: ignore
                        types.ChannelParticipantBanned,
                    )
                    return not permissions.participant.banned_rights.send_messages

                banned_rights = await self.client.get_permissions(entity)
                assert isinstance(banned_rights, types.ChatBannedRights)

                return not banned_rights.send_messages

            except Exception as e:
                logger.warning(f"Failed to get permissions for entity {entity}: {e}")
                return False

    async def search_dialogs(
        self, query: str, limit: int, global_search: bool = False
    ) -> list[Dialog]:
        """Search for users, groups, and channels globally.

        Args:
            query (`str`): The search query.
            limit (`int`): Maximum number of results to return.
            global_search (`bool`, optional): Whether to search globally.
                Defaults to False.

        Returns:
            `list[Dialog]`: A list of Dialog objects representing the search results.

        Raises:
            `ValueError`: If the query is empty or the limit is not greater than 0.
        """
        if not query:
            raise ValueError("Query cannot be empty!")

        if limit <= 0:
            raise ValueError("Limit must be greater than 0!")

        response: Any = await self.client(  # type: ignore
            functions.contacts.SearchRequest(
                q=query,
                limit=limit,
            )
        )

        assert isinstance(response, types.contacts.Found)

        priority: dict[int, int] = {}
        for i, peer in enumerate(
            itertools.chain(response.my_results, response.results)
            if global_search
            else response.my_results
        ):
            peer_id = await self.client.get_peer_id(peer)
            priority[peer_id] = i

        result: list[Dialog] = []
        for x in itertools.chain(response.users, response.chats):
            if isinstance(x, hints.Entity):
                peer_id = await self.client.get_peer_id(x)
                if peer_id in priority:
                    can_send_message = await self._can_send_message(x)
                    try:
                        dialog = Dialog.from_entity(x, can_send_message)
                        result.append(dialog)
                    except Exception as e:
                        logger.warning(f"Failed to get dialog for entity {x.id}: {e}")

        # Sort results based on priority
        result.sort(key=lambda x: priority.get(x.id))  # type: ignore

        return result

    async def _ensure_forum(self, entity: str | int) -> types.Channel:
        """Resolve an entity and ensure it is a forum-enabled supergroup."""

        _entity: Any = await self.client.get_entity(entity)
        if not isinstance(_entity, types.Channel) or not _entity.forum:
            raise ValueError(f"Entity {entity} is not a forum-enabled supergroup.")
        return _entity

    async def get_topics(
        self,
        entity: str | int,
        limit: int = 20,
        query: str | None = None,
    ) -> Topics:
        """List forum topics in a forum-enabled supergroup.

        Args:
            entity (`str | int`): The forum supergroup identifier.
            limit (`int`, optional): Maximum number of topics to return.
                Defaults to 20.
            query (`str`, optional): Optional text to filter topics by title.

        Returns:
            `Topics`: The matching topics and total topic count.
        """

        if limit <= 0:
            raise ValueError("Limit must be greater than 0!")

        _entity: Any = await self._ensure_forum(entity)
        peer: Any = await self.client.get_input_entity(_entity)
        topics: list[ForumTopic] = []
        offset_date: datetime | None = None
        offset_id = 0
        offset_topic = 0
        total = 0

        while len(topics) < limit:
            chunk_size = min(100, limit - len(topics))
            response: Any = await self.client(  # type: ignore
                functions.messages.GetForumTopicsRequest(
                    peer=peer,
                    q=query,
                    offset_date=offset_date,
                    offset_id=offset_id,
                    offset_topic=offset_topic,
                    limit=chunk_size,
                )
            )
            assert isinstance(response, types.messages.ForumTopics)
            total = response.count

            if not response.topics:
                break

            for raw_topic in response.topics:
                topic = ForumTopic.from_topic(raw_topic)
                if topic is not None:
                    topics.append(topic)

            if len(response.topics) < chunk_size:
                break

            last = response.topics[-1]
            next_offset_date = getattr(last, "date", None)
            next_offset_id = getattr(last, "top_message", 0) or getattr(last, "id", 0)
            next_offset_topic = getattr(last, "id", 0)
            if (
                next_offset_date == offset_date
                and next_offset_id == offset_id
                and next_offset_topic == offset_topic
            ):
                break
            offset_date = next_offset_date
            offset_id = next_offset_id
            offset_topic = next_offset_topic

        return Topics(topics=topics[:limit], count=total)

    async def get_topic(self, entity: str | int, topic_id: int) -> ForumTopic:
        """Get a single forum topic by its ID.

        Args:
            entity (`str | int`): The forum supergroup identifier.
            topic_id (`int`): The ID of the topic.

        Returns:
            `ForumTopic`: The requested topic.

        Raises:
            `ValueError`: If the topic does not exist or was deleted.
        """

        if topic_id <= 0:
            raise ValueError("Topic ID must be greater than 0!")

        _entity: Any = await self._ensure_forum(entity)
        peer: Any = await self.client.get_input_entity(_entity)
        response: Any = await self.client(  # type: ignore
            functions.messages.GetForumTopicsByIDRequest(
                peer=peer,
                topics=[topic_id],
            )
        )
        assert isinstance(response, types.messages.ForumTopics)

        for raw_topic in response.topics:
            topic = ForumTopic.from_topic(raw_topic)
            if topic is not None:
                return topic

        raise ValueError(f"Topic {topic_id} not found or deleted in {entity}.")

    async def get_topic_from_link(self, link: str) -> ForumTopic:
        """Get a forum topic from a Telegram topic link.

        Handles links like `https://t.me/username/2242`, where the trailing
        number is the topic ID.

        Args:
            link (`str`): The Telegram topic link.

        Returns:
            `ForumTopic`: The topic referenced by the link.

        Raises:
            `ValueError`: If the link is not a valid Telegram topic link.
        """

        parsed_result = parse_telegram_url(link)

        if parsed_result is None:
            raise ValueError(f"Could not parse valid entity/topic ID from link: {link}")

        entity, topic_id = parsed_result
        return await self.get_topic(entity, topic_id)

    async def export_chat_markdown(
        self,
        entity: str | int,
        limit: int = 1000,
        topic_id: int | None = None,
        path: str | None = None,
    ) -> ExportedChat:
        """Export a chat or forum topic to a Markdown file without media.

        Args:
            entity (`str | int`): The chat, group, channel, or forum identifier.
            limit (`int`, optional): Maximum number of messages to export.
                Defaults to 1000.
            topic_id (`int`, optional): Export only messages from this forum
                topic. Defaults to None.
            path (`str`, optional): Directory to save the Markdown file.
                Defaults to the XDG state `exports` directory.

        Returns:
            `ExportedChat`: Details about the generated Markdown file.
        """

        if limit <= 0:
            raise ValueError("Limit must be greater than 0!")

        _entity: Any = await self.client.get_entity(entity)
        dialog = Dialog.from_entity(_entity)
        topic: ForumTopic | None = None
        if topic_id is not None:
            topic = await self.get_topic(entity, topic_id)

        iter_kwargs: dict[str, Any] = {}
        if topic_id is not None:
            iter_kwargs["reply_to"] = topic_id

        converted_messages: list[Message] = []
        async for raw_message in self.client.iter_messages(  # type: ignore
            _entity,
            **iter_kwargs,
        ):
            if not isinstance(raw_message, patched.Message) or isinstance(
                raw_message, patched.MessageService | patched.MessageEmpty
            ):
                continue
            if raw_message.date is None:
                continue

            converted_messages.append(Message.from_message(raw_message))
            if len(converted_messages) >= limit:
                break

        converted_messages.reverse()

        sender_cache: dict[int, str] = {}
        lines: list[str] = [
            f"# {dialog.title}",
            "",
            f"- **Chat ID:** `{dialog.id}`",
            f"- **Type:** {dialog.type.value}",
        ]
        if dialog.username:
            lines.append(f"- **Username:** @{dialog.username}")
        if topic is not None:
            lines.append(f"- **Topic:** {topic.title} (`{topic.id}`)")
        exported_at = datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S UTC")
        lines.extend(
            [
                f"- **Exported at:** {exported_at}",
                f"- **Messages:** {len(converted_messages)}",
                "",
                "---",
                "",
            ]
        )

        for message in converted_messages:
            sender = "Unknown"
            if message.sender_id is not None:
                if message.sender_id not in sender_cache:
                    try:
                        sender_entity = await self.client.get_entity(message.sender_id)
                        sender_cache[message.sender_id] = utils.get_display_name(  # type: ignore
                            sender_entity
                        )
                    except Exception:
                        sender_cache[message.sender_id] = str(message.sender_id)
                sender = sender_cache[message.sender_id]

            lines.extend(
                [
                    f"## Message `{message.message_id}`",
                    "",
                    "- **Sender:** "
                    + sender
                    + (
                        f" (`{message.sender_id}`)"
                        if message.sender_id is not None
                        else ""
                    ),
                ]
            )
            date = (
                message.date.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S UTC")
                if message.date is not None
                else "Unknown"
            )
            lines.append(f"- **Date:** {date}")
            if message.reply_to is not None:
                lines.append(f"- **Reply to:** `{message.reply_to}`")
            if message.topic_id is not None:
                lines.append(f"- **Topic ID:** `{message.topic_id}`")
            if message.media is not None:
                lines.append("- **Media:** omitted")
            lines.append("")

            body = message.message or ""
            if body:
                lines.append(body)
            elif message.media is not None:
                lines.append("_[Media omitted]_")
            else:
                lines.append("_[Empty message]_")
            lines.extend(["", "---", ""])

        safe_title = re.sub(r"[^A-Za-z0-9._-]+", "_", dialog.title).strip("_") or "chat"
        topic_suffix = f"_topic{topic_id}" if topic_id is not None else ""
        filename = f"{safe_title}{topic_suffix}_{uuid.uuid4().hex[:8]}.md"
        output_dir = Path(path) if path else self._exports_dir
        output_dir.mkdir(parents=True, exist_ok=True)
        filepath = output_dir / filename
        filepath.write_text("\n".join(lines), encoding="utf-8")

        return ExportedChat(
            path=str(filepath.resolve()),
            message_count=len(converted_messages),
            dialog=dialog,
            topic_id=topic_id,
            topic=topic,
        )
