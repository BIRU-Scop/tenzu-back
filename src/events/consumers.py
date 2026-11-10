# Copyright (C) 2024-2026 BIRU
#
# This file is part of Tenzu.
#
# Tenzu is free software: you can redistribute it and/or modify it
# under the terms of the GNU Affero General Public License as published
# by the Free Software Foundation, either version 3 of the License, or (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.
# See the GNU Affero General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License
# along with this program. If not, see <https://www.gnu.org/licenses/>.
#
# You can contact BIRU at ask@biru.sh
import asyncio
import logging
import time
from enum import IntEnum
from functools import cached_property
from typing import Any, NamedTuple
from urllib.parse import parse_qs

import orjson
from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncJsonWebsocketConsumer
from django.conf import settings
from django.contrib.auth.models import AnonymousUser
from django.db import DatabaseError
from pycrdt import (
    Doc,
    TransactionEvent,
    YMessageType,
    YSyncMessageType,
    merge_updates,
)
from pycrdt.websocket.django_channels_consumer import YjsConsumer
from pydantic import ValidationError

from commons.exceptions.api import ForbiddenError
from commons.utils.uuid import decode_b64str_to_uuid
from events.actions import (
    SIGNOUT_COMMAND,
    Action,
    ActionResponse,
    SystemResponse,
    channel_login,
)
from ninja_jwt.exceptions import AuthenticationFailed
from permissions import check_permissions, has_permissions
from stories.stories import services as stories_services
from stories.stories.models import Story
from stories.stories.permissions import StoryPermissionsCheck
from stories.stories.services.exceptions import StoryNoLongerExistsError

event_logger = logging.getLogger("events.consumers.event")
collaboration_logger = logging.getLogger("events.consumers.collaboration")


class EventConsumer(AsyncJsonWebsocketConsumer):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._subscribed_channels: set[str] = set()

    async def connect(self):
        self.scope["user"] = AnonymousUser()
        event_logger.debug("Connected")
        await self.accept()

    async def receive_json(self, content, **kwargs):
        try:
            action = Action(action=content)

            event_logger.debug(f"Received action {content['command']}")
            await action.action.run(self)
        except ValidationError as e:
            await self.emit_event(
                {
                    "event": SystemResponse(
                        status="error",
                        content={"detail": "invalid-action", "error": e.errors()},
                    ).model_dump()
                }
            )

    async def disconnect(self, code):
        if self._subscribed_channels:
            event_logger.debug(
                f"Unsubscribing from {len(self._subscribed_channels)} channel(s): "
                f"{', '.join(sorted(self._subscribed_channels))}"
            )
            await asyncio.gather(
                *[
                    self.channel_layer.group_discard(channel, self.channel_name)
                    for channel in self._subscribed_channels
                ],
                return_exceptions=True,
            )
            self._subscribed_channels.clear()
        event_logger.debug(f"Disconnected : code {code}")

    async def broadcast_action_response(self, channel: str, action: ActionResponse):
        """
        use this to broadcast a action response
        """
        await self.channel_layer.group_send(
            channel,
            {
                "type": "send_action_response",
                "data": action.model_dump(),
                "sender_channel_name": self.channel_name,
            },
        )

    async def send_action_response(self, action: dict[str, Any]):
        data = action["data"]
        if data.get("action", {}).get("command") != SIGNOUT_COMMAND:
            await self.send_json(data)
            return
        if action.get("sender_channel_name") == self.channel_name:
            return
        await self.sign_out()
        await self.send_json(data)

    async def send_without_broadcast_action_response(self, action: dict[str, Any]):
        await self.send_json(action)

    async def subscribe(self, channel: str):
        await self.channel_layer.group_add(channel, self.channel_name)
        self._subscribed_channels.add(channel)

    async def unsubscribe(self, channel: str):
        await self.channel_layer.group_discard(channel, self.channel_name)
        self._subscribed_channels.discard(channel)

    def is_subscribed(self, channel: str) -> bool:
        return channel in self._subscribed_channels

    async def unsubscribe_all(self) -> None:
        for channel in list(self._subscribed_channels):
            await self.unsubscribe(channel)
            event_logger.debug(f"Unsubscribe channel {channel}")

    async def sign_out(self) -> None:
        await self.unsubscribe_all()
        self.scope["user"] = AnonymousUser()

    async def emit_event(self, event):
        await self.send_json(event["event"])


class CollaborationCloseCode(IntEnum):
    INVALID_ID = 4400
    UNAUTHENTICATED = 4401
    FORBIDDEN = 4403
    NOT_FOUND = 4404
    MODIFY_PERMISSION_LOST = 4490


SYNC_ANSWER_WRITE_MESSAGE_HEADER = bytes(
    [YMessageType.SYNC, YSyncMessageType.SYNC_STEP2]
)
CHANGE_UPDATE_WRITE_MESSAGE_HEADER = bytes(
    [YMessageType.SYNC, YSyncMessageType.SYNC_UPDATE]
)
WRITE_MESSAGE_HEADERS = {
    SYNC_ANSWER_WRITE_MESSAGE_HEADER,
    CHANGE_UPDATE_WRITE_MESSAGE_HEADER,
}


class PendingUpdate(NamedTuple):
    received_at: float
    update: bytes


class CollaborationConsumer(YjsConsumer):
    """
    WebSocket consumer for collaborative document editing using Yjs CRDT.
    Handles real-time synchronisation and debounced persistence to the database.
    """

    def __init__(self):
        super().__init__()
        self.story: Story | None = None
        self._can_modify_story = False
        self._permissions_checked_at = 0.0
        self._pending_updates: list[PendingUpdate] = []
        self._flush_task: asyncio.Task | None = None
        self._flush_lock = asyncio.Lock()

    async def connect(self) -> None:
        try:
            self.scope["user"] = await self.authenticate_connection()
            project_id, story_ref = self.project_uuid, self.story_ref
            self.story = await stories_services.get_story(
                project_id=project_id, ref=story_ref
            )
            await self.check_story_permissions()
        except AuthenticationFailed:
            await self.refuse(CollaborationCloseCode.UNAUTHENTICATED)
        except ValueError:
            await self.refuse(CollaborationCloseCode.INVALID_ID)
        except Story.DoesNotExist:
            await self.refuse(CollaborationCloseCode.NOT_FOUND)
        except ForbiddenError:
            await self.refuse(CollaborationCloseCode.FORBIDDEN)
        else:
            await super().connect()
            collaboration_logger.debug(f"Connected {project_id}/{story_ref}")

    async def refuse(self, code: CollaborationCloseCode) -> None:
        self.story = None
        kwargs = self.scope["url_route"]["kwargs"]
        collaboration_logger.debug(
            f"Connection refused ({code.name}) {kwargs['project_id']}/{kwargs['story_ref']}"
        )
        await self.accept()
        await self.close(code=int(code))

    async def authenticate_connection(self):
        query_params = parse_qs(self.scope.get("query_string", b"").decode("utf-8"))
        token = query_params.get("token", [None])[0]
        if not token:
            raise AuthenticationFailed("Missing authentication token")
        return await database_sync_to_async(channel_login)(token)

    @cached_property
    def project_uuid(self):
        return decode_b64str_to_uuid(self.scope["url_route"]["kwargs"]["project_id"])

    @cached_property
    def story_ref(self) -> int:
        return int(self.scope["url_route"]["kwargs"]["story_ref"])

    def make_room_name(self) -> str:
        """
        Generates a unique room name for the collaborative editing session.
        Groups users editing the same story in the same project into one room.
        """
        return f"{self.project_uuid}-{self.story_ref}"

    async def make_ydoc(self) -> Doc:
        """
        Creates and initialises a Yjs document for collaborative editing.
        Loads existing document state from the database if available.
        """
        doc = await stories_services.get_story_description_doc(story=self.story)
        # never fires for a reader: receive drops the updates before the doc gets modified
        doc.observe(self.on_update_event)
        return doc

    async def check_story_permissions(self) -> None:
        user = self.scope["user"]
        await check_permissions(
            permissions=StoryPermissionsCheck.VIEW.value, user=user, obj=self.story
        )
        self._can_modify_story = await has_permissions(
            permissions=StoryPermissionsCheck.MODIFY.value, user=user, obj=self.story
        )
        self._permissions_checked_at = time.monotonic()

    async def receive(self, text_data=None, bytes_data=None) -> None:
        """
        Handles incoming WebSocket messages.
        Intercepts custom commands before delegating to YjsConsumer for binary data.
        """

        if self.story is None:
            return
        permissions_age = time.monotonic() - self._permissions_checked_at
        if permissions_age > settings.EVENTS_COLLABORATION_PERMISSION_TTL:
            if not await self.recheck_story_permissions():
                return  # socket has been closed
        if text_data is not None:
            await self.receive_text(text_data)
        elif self._can_modify_story or bytes_data[:2] not in WRITE_MESSAGE_HEADERS:
            await super().receive(bytes_data=bytes_data)

    async def receive_text(self, text_data: str) -> None:
        is_save_now = orjson.loads(text_data) == {"command": "save_now"}
        if not (is_save_now and self._can_modify_story):
            return
        is_saved = await self.flush()
        if self.story is None:
            return
        status = {"type": "save_status", "status": "saved" if is_saved else "error"}
        await self.send(text_data=orjson.dumps(status).decode())

    async def recheck_story_permissions(self) -> bool:
        was_writer = self._can_modify_story
        try:
            await self.check_story_permissions()
        except ForbiddenError:
            close_code = CollaborationCloseCode.FORBIDDEN
        else:
            if not was_writer or self._can_modify_story:
                return True
            close_code = CollaborationCloseCode.MODIFY_PERMISSION_LOST
        collaboration_logger.info(
            f"Permission lost ({close_code.name}) {self.project_uuid}/{self.story_ref}"
        )
        await self.flush()
        if self.story is not None:
            await self.close(code=int(close_code))
            self.story = None
        return False

    def on_update_event(self, event: TransactionEvent) -> None:
        """
        Called whenever the Yjs document is updated.
        Schedules a debounced save operation.
        """
        self._pending_updates.append(PendingUpdate(time.monotonic(), event.update))
        self.cancel_scheduled_flush()
        pending_for = time.monotonic() - self._pending_updates[0].received_at
        delay = min(
            settings.EVENTS_COLLABORATION_FLUSH_DELAY,
            max(0.0, settings.EVENTS_COLLABORATION_FLUSH_MAX_WAIT - pending_for),
        )
        self._flush_task = asyncio.create_task(self.flush_after(delay))

    async def flush_after(self, delay: float) -> None:
        await asyncio.sleep(delay)
        await self.flush()

    async def flush(self) -> bool:
        async with self._flush_lock:
            if not self._pending_updates:
                return True
            pending, self._pending_updates = self._pending_updates, []
            try:
                await stories_services.append_story_description_update(
                    story=self.story,
                    update=merge_updates(
                        *(pending_update.update for pending_update in pending)
                    ),
                )
            except StoryNoLongerExistsError:
                collaboration_logger.info(
                    f"Story deleted during the session {self.project_uuid}/{self.story_ref}"
                )
                self._pending_updates = []
                self.story = None
                await self.close(code=int(CollaborationCloseCode.NOT_FOUND))
                return True  # nothing left to write
            except DatabaseError as e:
                self._pending_updates = pending + self._pending_updates
                pending_for = time.monotonic() - pending[0].received_at
                collaboration_logger.warning(
                    f"Flush failed ({type(e).__name__}) {self.project_uuid}/{self.story_ref}:"
                    f" an update is pending for {pending_for:.0f}s"
                )
                return False
            return True

    def cancel_scheduled_flush(self) -> None:
        if self._flush_task is not None and not self._flush_lock.locked():
            self._flush_task.cancel()
            self._flush_task = None

    async def disconnect(self, code: int) -> None:
        if self.room_name is None:
            return
        self.cancel_scheduled_flush()
        for attempt in range(settings.EVENTS_COLLABORATION_FLUSH_RETRIES):
            if attempt:
                await asyncio.sleep(
                    settings.EVENTS_COLLABORATION_FLUSH_RETRY_DELAY_SECONDS
                )
            if await self.flush():
                break
        else:
            collaboration_logger.error(
                f"Pending update lost at disconnect {self.project_uuid}/{self.story_ref}",
            )
        collaboration_logger.debug(f"Disconnected {self.project_uuid}/{self.story_ref}")
        await super().disconnect(code)
