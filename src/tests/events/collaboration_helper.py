# Copyright (C) 2026 BIRU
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
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import timedelta

from channels.testing import WebsocketCommunicator
from django.conf import settings
from pycrdt import (
    Doc,
    create_sync_message,
    create_update_message,
    read_message,
    write_message,
)

from configurations.asgi import application
from events.consumers import SYNC_ANSWER_WRITE_MESSAGE_HEADER, CollaborationCloseCode
from ninja_jwt.tokens import AccessToken
from permissions.choices import ProjectPermissions
from projects.memberships import services as project_memberships_services
from projects.memberships.models import ProjectMembership
from projects.projects.models import Project
from stories.stories import services as stories_services
from stories.stories.models import Story, StoryDescriptionUpdate
from tests.utils import factories as f
from tests.utils.bad_params import INVALID_B64ID, NOT_EXISTING_REF
from users.models import User

ORIGIN_HEADER = (b"origin", f"http://{settings.ALLOWED_HOSTS[0]}".encode())
FLUSH_TIMEOUT_SECONDS = 2
POLL_INTERVAL_SECONDS = 0.01
SIGNIN_TIMEOUT_SECONDS = 0.05
WRITER_PERMISSIONS = [
    ProjectPermissions.VIEW_STORY.value,
    ProjectPermissions.MODIFY_STORY.value,
]
READER_PERMISSIONS = [ProjectPermissions.VIEW_STORY.value]
INVALID_TOKEN = "not-a-token"
SYNC_STEP1_MESSAGE = create_sync_message(Doc())
MISSING_TOKEN_SIGNIN_MESSAGE = {"command": "signin"}
REFUSAL_CLOSE_CODES = {
    "not-json": CollaborationCloseCode.UNAUTHENTICATED,
    "missing-token": CollaborationCloseCode.UNAUTHENTICATED,
    "invalid-token": CollaborationCloseCode.UNAUTHENTICATED,
    "expired-token": CollaborationCloseCode.UNAUTHENTICATED,
    "invalid-project-id": CollaborationCloseCode.INVALID_ID,
    "non-numeric-story-ref": CollaborationCloseCode.INVALID_ID,
    "unknown-story": CollaborationCloseCode.NOT_FOUND,
    "non-member": CollaborationCloseCode.FORBIDDEN,
}


##########################################################
# messages
##########################################################


async def drain_messages(communicator: WebsocketCommunicator) -> list[bytes | str]:
    messages: list[bytes | str] = []
    while not await communicator.receive_nothing():
        messages.append(await communicator.receive_from())
    return messages


async def receive_messages(communicator: WebsocketCommunicator) -> list[bytes | str]:
    return [await communicator.receive_from(), *await drain_messages(communicator)]


async def read_state(communicator: WebsocketCommunicator) -> bytes:
    await communicator.send_to(bytes_data=SYNC_STEP1_MESSAGE)
    return await receive_state(communicator)


async def receive_state(communicator: WebsocketCommunicator) -> bytes:
    while True:
        message = await communicator.receive_from()
        if message[:2] == SYNC_ANSWER_WRITE_MESSAGE_HEADER:
            return read_message(message[2:])


def close_event(code: int) -> dict:
    return {"type": "websocket.close", "code": code}


async def send_update(communicator: WebsocketCommunicator, update: bytes) -> None:
    await communicator.send_to(bytes_data=create_update_message(update))


def make_sync_step2_message(update: bytes) -> bytes:
    return SYNC_ANSWER_WRITE_MESSAGE_HEADER + write_message(update)


def make_signin_message(token: str) -> dict:
    return {"command": "signin", "token": token}


async def send_signin(communicator: WebsocketCommunicator, user: User) -> None:
    await communicator.send_json_to(
        make_signin_message(str(AccessToken.for_user(user)))
    )


##########################################################
# database
##########################################################


async def wait_for_description_updates(story: Story, count: int) -> list[bytes]:
    deadline = time.monotonic() + FLUSH_TIMEOUT_SECONDS
    while True:
        updates = [
            row.update
            async for row in StoryDescriptionUpdate.objects.filter(
                story=story
            ).order_by("id")
        ]
        if len(updates) >= count or time.monotonic() >= deadline:
            return updates
        await asyncio.sleep(POLL_INTERVAL_SECONDS)


async def count_description_updates(story: Story) -> int:
    return await StoryDescriptionUpdate.objects.filter(story=story).acount()


async def demote_to_reader(membership: ProjectMembership) -> None:
    await project_memberships_services.update_project_role(
        membership.role, values={"permissions": READER_PERMISSIONS}
    )


async def delete_story(story: Story) -> None:
    await stories_services.delete_story(story, deleted_by=story.project.created_by)


##########################################################
# connected clients
##########################################################


@asynccontextmanager
async def open_connection(
    project: Project, story_ref: int | str, *, project_id: str | None = None
) -> AsyncIterator[WebsocketCommunicator]:
    communicator = WebsocketCommunicator(
        application,
        f"/collaboration/{project_id or project.b64id}/{story_ref}",
        headers=[ORIGIN_HEADER],
    )
    connected, _ = await communicator.connect()
    assert connected, "the consumer accepts every connection, a refusal comes later"
    try:
        yield communicator
    finally:
        await communicator.disconnect()


@asynccontextmanager
async def connect(
    user: User, project: Project, story_ref: int | str
) -> AsyncIterator[WebsocketCommunicator]:
    async with open_connection(project, story_ref) as communicator:
        await send_signin(communicator, user)
        # its own SYNC_STEP1: the signin is accepted and the consumer is in the room
        assert (await communicator.receive_from())[:2] == SYNC_STEP1_MESSAGE[:2]
        yield communicator


@asynccontextmanager
async def connected_writer(story: Story) -> AsyncIterator[WebsocketCommunicator]:
    membership = await f.create_member(story.project, WRITER_PERMISSIONS)
    async with connect(membership.user, story.project, story.ref) as writer:
        yield writer


@asynccontextmanager
async def connected_reader(story: Story) -> AsyncIterator[WebsocketCommunicator]:
    membership = await f.create_member(story.project, READER_PERMISSIONS)
    async with connect(membership.user, story.project, story.ref) as reader:
        yield reader


@asynccontextmanager
async def refused_connection(
    story: Story, refusal: str
) -> AsyncIterator[WebsocketCommunicator]:
    owner = story.project.created_by
    project_id = None
    story_ref: int | str = story.ref
    signin_message: dict | str = make_signin_message(str(AccessToken.for_user(owner)))
    match refusal:
        case "not-json":
            signin_message = "not json"
        case "missing-token":
            signin_message = MISSING_TOKEN_SIGNIN_MESSAGE
        case "invalid-token":
            signin_message = make_signin_message(INVALID_TOKEN)
        case "expired-token":
            expired_token = AccessToken.for_user(owner)
            expired_token.set_exp(lifetime=timedelta(seconds=-1))
            signin_message = make_signin_message(str(expired_token))
        case "invalid-project-id":
            project_id = INVALID_B64ID
        case "non-numeric-story-ref":
            story_ref = "abc"
        case "unknown-story":
            story_ref = NOT_EXISTING_REF
        case "non-member":
            non_member = await f.create_user()
            signin_message = make_signin_message(str(AccessToken.for_user(non_member)))
        case _:
            raise ValueError(refusal)
    async with open_connection(
        story.project, story_ref, project_id=project_id
    ) as communicator:
        if isinstance(signin_message, str):
            await communicator.send_to(text_data=signin_message)
        else:
            await communicator.send_json_to(signin_message)
        yield communicator
