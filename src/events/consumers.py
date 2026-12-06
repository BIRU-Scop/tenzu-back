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
from typing import Any, Literal
from uuid import UUID

from channels.db import database_sync_to_async
from channels.generic.websocket import (
    AsyncJsonWebsocketConsumer,
    AsyncWebsocketConsumer,
)
from django.conf import settings
from django.contrib.auth.models import AnonymousUser
from pycrdt import (
    Doc,
    YMessageType,
    YSyncMessageType,
    create_sync_message,
    handle_sync_message,
)
from pydantic import ValidationError

from commons.exceptions.api import ForbiddenError
from commons.utils.uuid import decode_b64str_to_uuid
from events.actions import (
    SIGNOUT_COMMAND,
    Action,
    ActionResponse,
    SignInAction,
    SystemResponse,
    channel_login,
)
from events.update_buffer import UpdateBuffer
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


# y-protocols queryAwareness (type 3, no body), which pycrdt does not declare
QUERY_AWARENESS_MESSAGE = b"\x03"

ConnectionStep = Literal["awaiting_signin", "signed_in", "closed"]


class CollaborationConsumer(AsyncWebsocketConsumer):
    def __init__(self) -> None:
        super().__init__()
        self.story: Story | None = None
        self.room_name: str | None = None
        self.ydoc: Doc | None = None
        self._connection_step: ConnectionStep = "awaiting_signin"
        self._can_modify_story = False
        self._permissions_checked_at = 0.0
        self._signin_timeout_task: asyncio.Task | None = None
        self._pending_messages: list[bytes] = []
        self._update_buffer: UpdateBuffer | None = None

    async def connect(self) -> None:
        await self.accept()
        self._signin_timeout_task = asyncio.create_task(
            self.close_unauthenticated_after(
                settings.EVENTS_COLLABORATION_SIGNIN_TIMEOUT
            )
        )

    async def close_unauthenticated_after(self, delay: float) -> None:
        await asyncio.sleep(delay)
        await self.close(code=CollaborationCloseCode.UNAUTHENTICATED)

    async def sign_in(self, token: str) -> None:
        try:
            self.scope["user"] = await database_sync_to_async(channel_login)(token)
            project_id, story_ref = self.project_uuid, self.story_ref
            self.story = await stories_services.get_story(
                project_id=project_id, ref=story_ref
            )
            await self.check_story_permissions()
        except AuthenticationFailed:
            await self.close(code=CollaborationCloseCode.UNAUTHENTICATED)
        except ValueError:
            await self.close(code=CollaborationCloseCode.INVALID_ID)
        except Story.DoesNotExist:
            await self.close(code=CollaborationCloseCode.NOT_FOUND)
        except ForbiddenError:
            await self.close(code=CollaborationCloseCode.FORBIDDEN)
        else:
            self._connection_step = "signed_in"
            await self.join_room()
            # refresh the AWARENESS_MESSAGE to have the existing connected others users
            await self.group_send_message(QUERY_AWARENESS_MESSAGE)
            collaboration_logger.debug(f"Signed in {project_id}/{story_ref}")
            pending_messages, self._pending_messages = self._pending_messages, []
            for message in pending_messages:
                await self.receive(bytes_data=message)

    async def join_room(self) -> None:
        self.room_name = f"{self.project_uuid}-{self.story_ref}"

        self._update_buffer = UpdateBuffer(
            name=f"{self.project_uuid}/{self.story_ref}", write=self.write_update
        )
        self.ydoc = await stories_services.get_story_description_doc(story=self.story)

        self.ydoc.observe(lambda event: self._update_buffer.add(event.update))
        await self.channel_layer.group_add(self.room_name, self.channel_name)
        await self.group_send_message(create_sync_message(self.ydoc))

    async def group_send_message(self, message: bytes) -> None:
        await self.channel_layer.group_send(
            self.room_name, {"type": "send_message", "message": message}
        )

    async def close(self, code: int | None = None, reason: str | None = None) -> None:
        self._connection_step = "closed"
        # Daphne refuses an IntEnum as a close code
        await super().close(code=None if code is None else int(code), reason=reason)

    @cached_property
    def project_uuid(self) -> UUID:
        return decode_b64str_to_uuid(self.scope["url_route"]["kwargs"]["project_id"])

    @cached_property
    def story_ref(self) -> int:
        return int(self.scope["url_route"]["kwargs"]["story_ref"])

    async def check_story_permissions(self) -> None:
        user = self.scope["user"]
        await check_permissions(
            permissions=StoryPermissionsCheck.VIEW.value, user=user, obj=self.story
        )
        self._can_modify_story = await has_permissions(
            permissions=StoryPermissionsCheck.MODIFY.value, user=user, obj=self.story
        )
        self._permissions_checked_at = time.monotonic()

    async def receive(
        self, text_data: str | None = None, bytes_data: bytes | None = None
    ) -> None:
        if self._connection_step == "awaiting_signin":
            if text_data is None:
                if (
                    len(self._pending_messages)
                    < settings.EVENTS_COLLABORATION_SIGNIN_MAX_PENDING_MESSAGES
                ):
                    self._pending_messages.append(bytes_data)
                return

            self._signin_timeout_task.cancel()
            try:
                sign_in_action = SignInAction.model_validate_json(text_data)
            except ValidationError:
                await self.close(code=CollaborationCloseCode.UNAUTHENTICATED)
            else:
                await self.sign_in(sign_in_action.token)
            return
        if self._connection_step == "closed" or text_data is not None:
            return
        if not await self.recheck_story_permissions():
            return
        if not self._can_modify_story and bytes_data[:2] in WRITE_MESSAGE_HEADERS:
            return
        await self.group_send_message(bytes_data)
        if bytes_data[0] == YMessageType.SYNC:
            reply = handle_sync_message(bytes_data[1:], self.ydoc)
            if reply is not None:
                await self.group_send_message(reply)

    async def send_message(self, message_wrapper: dict[str, Any]) -> None:
        if self._connection_step != "signed_in":
            return
        if not await self.recheck_story_permissions():
            return
        await self.send(bytes_data=message_wrapper["message"])

    async def recheck_story_permissions(self) -> bool:
        permissions_age = time.monotonic() - self._permissions_checked_at
        if permissions_age <= settings.EVENTS_COLLABORATION_PERMISSION_TTL:
            return True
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
        await self._update_buffer.flush()
        await self.close(code=close_code)
        return False

    async def write_update(self, update: bytes) -> None:
        try:
            await stories_services.append_story_description_update(
                story=self.story, update=update
            )
        except StoryNoLongerExistsError:
            collaboration_logger.info(
                f"Story deleted during the session {self.project_uuid}/{self.story_ref}"
            )
            await self.close(code=CollaborationCloseCode.NOT_FOUND)

    async def disconnect(self, code: int) -> None:
        if self._signin_timeout_task is not None:
            self._signin_timeout_task.cancel()
        if self.room_name is None:
            return
        self._update_buffer.cancel_scheduled_flush()
        for attempt in range(settings.EVENTS_COLLABORATION_FLUSH_RETRIES):
            if attempt:
                await asyncio.sleep(
                    settings.EVENTS_COLLABORATION_FLUSH_RETRY_DELAY_SECONDS
                )
            if await self._update_buffer.flush():
                break
        else:
            collaboration_logger.error(
                f"Pending update lost at disconnect {self.project_uuid}/{self.story_ref}",
            )
        collaboration_logger.debug(f"Disconnected {self.project_uuid}/{self.story_ref}")
        await self.channel_layer.group_discard(self.room_name, self.channel_name)
